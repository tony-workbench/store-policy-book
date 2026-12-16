"""Pure rules for Store Policy Book: field views, status text, change explanations, seller notes, exports,
schema.org mapping and the record validator. No I/O here.
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, timedelta

from decisionkit.core.ids import digest
from decisionkit.core.policy_schema import FIELD_GROUPS, SCHEMA_ORG_MAP, STATUS, problems

from . import extract
from .pipeline import RULE_VERSION, field_diff, norm_value

GROUP_LABELS = {
    "return_window": "01 Return window", "category_exceptions": "02 Category exceptions", "holiday_extension": "03 Holiday extension",
    "membership_extension": "04 Membership extension", "non_returnable": "05 Non-returnable items", "price_adjustment": "06 Price adjustment",
    "refund_method": "07 Refund method", "return_fees": "08 Return fees",
}
STATUS_TEXT = {
    "stated": "Stated by the policy",
    "not_stated": "Not stated on the page",
    "explicitly_not_offered": "Explicitly not offered",
    "inaccessible": "Page could not be read (not the same as 'no')",
    "conflicting": "Conflicting passages: both kept, no value chosen",
    "pending_review": "Waiting for review: not used for any conclusion",
}
RESULT_TEXT = {
    "ok": "Policy found for this date and scope",
    "to_confirm": "Policy found; some fields need confirming",
    "needs_input": "Pick the merchant",
    "incomplete": "Could not complete: see what is missing",
    "stale": "Data source out of date: automatic conclusions frozen, history kept",
    "paused": "Paused by an operator switch",
}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _md(mmdd: str) -> str:
    m, d = mmdd.split("-")
    return f"{MONTHS[int(m) - 1]} {int(d)}"


def summarize(group: str, f: dict) -> str:
    """One plain sentence for a field (the quote stays the authority)."""
    st, v = f.get("status"), f.get("value")
    if st != "stated":
        return STATUS_TEXT.get(st, st)
    try:
        if group == "return_window":
            s = f"{v['days']} days from {v['start_event']}"
            if v.get("final_action"):
                s += f"; final action: {v['final_action']}"
            if v.get("first_day_counts") is False:
                s += "; the next day is day 1"
            elif v.get("first_day_counts") is True:
                s += "; the event day is day 1"
            if v.get("day_type"):
                s += f"; {v['day_type']} days"
            return s
        if group == "category_exceptions":
            parts = []
            for e in v:
                if e.get("rule") == "seller_terms":
                    parts.append("third-party sellers: seller's own terms")
                elif e.get("rule") == "return_in_store":
                    parts.append(f"{e['category']} bought in store: return in store")
                else:
                    parts.append(f"{e.get('opened') + ' ' if e.get('opened') else ''}{e['category']}: {e['days']} days from {e['start_event']}"
                                 + (f" if {e['condition']}" if e.get("condition") else "")
                                 + (f"; final action: {e['final_action']}" if e.get("final_action") else "")
                                 + (f" (not for {', '.join(e['exclusions'])})" if e.get("exclusions") else ""))
            return "; ".join(parts)
        if group == "holiday_extension":
            comb = {"later_of": "the later date applies", "replace": "replaces the regular window", "not_stated": "combination not stated"}
            return f"bought {_md(v['purchase_from'])} to {_md(v['purchase_to'])}: return until {_md(v['fixed_deadline'])}; {comb.get(v['combine'], v['combine'])}"
        if group == "membership_extension":
            parts = []
            for t in v:
                parts.append(f"{t['tier']}: " + (f"+{t['extra_days']} days" if t.get("extra_days") else
                                                   (f"{t['total_days']} days" if t.get("total_days") else t.get("benefit", "benefit"))))
            s = "; ".join(parts)
            if v and v[0].get("eligibility_from"):
                s += "; applies to purchases after joining"
            if v and v[0].get("stacks") is not None:
                s += "; stacks with holiday deadline" if v[0]["stacks"] else "; does not stack with holiday returns"
            return s
        if group == "non_returnable":
            labels = ", ".join(e["label"] + (f" ({', '.join(e['categories'])})" if e.get("categories") and e["categories"] != [e["label"]] else "")
                               for e in v)
            exc = sorted({x for e in v for x in e.get("exceptions", [])})
            return labels + (f" (except {', '.join(exc)})" if exc else "")
        if group == "price_adjustment":
            s = f"within {v['window_days']} days, against {v['compared_against'].replace('_', ' ')}"
            if v.get("proof"):
                s += f"; proof: {v['proof'].replace('_', ' ')}"
            if v.get("max_claims"):
                s += f"; up to {v['max_claims']} per item"
            return s
        if group == "refund_method":
            s = ", ".join(m.replace("_", " ") for m in v["methods"]) or "method not stated"
            p = v.get("processing")
            if p:
                s += f"; processed within {p['days']} {(p.get('day_type') or '') + ' ' if p.get('day_type') else ''}days"
            return s
        if group == "return_fees":
            parts = []
            if v.get("mail_shipping") == "free":
                parts.append("mail returns free")
            elif v.get("mail_fee"):
                parts.append(f"mail returns ${v['mail_fee']['minor'] / 100:.2f}")
            elif v.get("mail_shipping"):
                parts.append(f"mail: {v['mail_shipping']}")
            if v.get("store") == "free":
                parts.append("store returns free")
            for r in v.get("restocking", []):
                parts.append(f"{r['percent']}% restocking on {r['category']}")
            return "; ".join(parts) or "fees stated"
    except (KeyError, TypeError):
        pass
    return json.dumps(v, sort_keys=True)


def field_view(record: dict, group: str) -> dict:
    f = record["fields"][group]
    return {"group": group, "label": GROUP_LABELS[group], "status": f["status"], "status_text": STATUS_TEXT[f["status"]],
            "value": f.get("value"), "summary": summarize(group, f), "evidence": f.get("evidence", []),
            "source_url": record.get("source_url"), "fetched_at": record.get("fetched_at"),
            "effective_from": record.get("effective_from"), "effective_to": record.get("effective_to"),
            "effective_from_basis": record.get("effective_from_basis"), "reviewer": record.get("reviewer"),
            "review_status": record.get("review_status"), "review_reasons": f.get("review_reasons", []),
            "note": f.get("note", ""), "readings": f.get("readings")}


def inaccessible_view(reason: str, url: str | None = None) -> list[dict]:
    return [{"group": g, "label": GROUP_LABELS[g], "status": "inaccessible", "status_text": STATUS_TEXT["inaccessible"], "value": None,
             "summary": reason, "evidence": [], "source_url": url, "fetched_at": None, "effective_from": None, "effective_to": None,
             "effective_from_basis": None, "reviewer": None, "review_status": None, "review_reasons": [reason], "note": reason}
            for g in FIELD_GROUPS]


def exceptions(record: dict) -> list[dict]:
    """Rules that change the default window for some items or buyers."""
    out = []
    f = record["fields"]
    for e in (f["category_exceptions"].get("value") or []) if f["category_exceptions"]["status"] == "stated" else []:
        out.append({"kind": "category", "detail": e})
    for e in (f["non_returnable"].get("value") or []) if f["non_returnable"]["status"] == "stated" else []:
        out.append({"kind": "non_returnable", "detail": e})
    if f["holiday_extension"]["status"] == "stated":
        out.append({"kind": "holiday", "detail": f["holiday_extension"]["value"]})
    for e in (f["membership_extension"].get("value") or []) if f["membership_extension"]["status"] == "stated" else []:
        out.append({"kind": "membership", "detail": e})
    return out


# ------------------------------------------------------------------------------------------------ dates (simplified)
def _add_days(start: date, n: int, day_type: str | None) -> date:
    if day_type != "business":
        return start + timedelta(days=n)
    d, left = start, n
    while left > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            left -= 1
    return d


def window_end(record: dict, order: dict) -> dict:
    """Simplified last-day calculation used for change explanations and the developer comparison.
    Return By owns the full date rules. Returns {date, certainty, basis, reasons}."""
    f = record["fields"]
    rw = f["return_window"]
    reasons = []
    if rw["status"] != "stated":
        return {"date": None, "certainty": "to_confirm", "basis": [], "reasons": [f"return window is {rw['status']}"]}
    v = rw["value"]
    days, start_event, day_type = v["days"], v["start_event"], v.get("day_type")
    basis = ["return_window"]
    cat = (order.get("category") or "").lower()
    tags = {str(t).lower() for t in (order.get("tags") or [])}
    if cat and f["non_returnable"]["status"] == "stated":
        for e in f["non_returnable"]["value"]:
            if not (e["label"] == cat or cat in [c.lower() for c in e.get("categories", [])]):
                continue
            if order.get("defective") and "defective" in e.get("exceptions", []):
                reasons.append(f"{cat} is excluded as {e['label']}, but defective items are an exception")
                continue
            if e.get("condition") == "opened" and order.get("opened") is not True:
                if order.get("opened") is False:
                    continue
                return {"date": None, "certainty": "to_confirm", "basis": ["non_returnable"], "returnable": None,
                        "reasons": [f"{cat} cannot be returned once opened ({e['label']}); whether this item is opened is not known"]}
            return {"date": None, "certainty": "confirmed", "basis": ["non_returnable"], "reasons": [f"{cat} is not returnable ({e['label']})"],
                    "returnable": False}
    if cat and f["category_exceptions"]["status"] == "stated":
        for e in f["category_exceptions"]["value"]:
            if e.get("days") and e["category"] == cat:
                excl = [x.lower() for x in e.get("exclusions") or []]
                if excl and tags & set(excl):
                    reasons.append(f"the {cat} exception excludes {', '.join(sorted(tags & set(excl)))}; the regular window applies")
                    continue
                days, start_event = e["days"], e.get("start_event") or start_event
                basis.append("category_exceptions")
                if excl and not tags:
                    reasons.append(f"the {cat} exception does not apply to {', '.join(excl)}; the exception's (shorter) window is shown")
    ev = order.get("delivery_date") if start_event == "delivery" else order.get("purchase_date")
    if not ev:
        return {"date": None, "certainty": "to_confirm", "basis": basis, "reasons": [f"{start_event} date not known"]}
    start = date.fromisoformat(ev)
    # Day one: when the event day counts, N days end on start + N - 1; when the next day is day 1, on start + N. When the
    # page does not say, the earlier deadline (start + N - 1) is the safe reading.
    first = v.get("first_day_counts")
    offset = -1 if first in (True, None) else 0
    if first is None:
        reasons.append("the page does not say whether the event day counts; the earlier deadline is shown")
    end = _add_days(start, days + offset, day_type)
    tier = order.get("member_tier")
    if tier and f["membership_extension"]["status"] == "stated":
        for t in f["membership_extension"]["value"]:
            if t["tier"].lower() == tier.lower():
                if t.get("extra_days"):
                    end = _add_days(end, t["extra_days"], day_type)
                if t.get("total_days"):
                    end = max(end, _add_days(start, t["total_days"] + offset, day_type))
                basis.append("membership_extension")
    certainty = "confirmed" if not reasons else "conservative"
    he = f["holiday_extension"]
    if he["status"] == "stated" and order.get("purchase_date"):
        p = date.fromisoformat(order["purchase_date"])
        hv = he["value"]
        y = p.year
        frm = date(y if int(hv["purchase_from"][:2]) <= p.month else y - 1, int(hv["purchase_from"][:2]), int(hv["purchase_from"][3:]))
        to_year = frm.year + (1 if hv["purchase_to"] < hv["purchase_from"] else 0)
        to = date(to_year, int(hv["purchase_to"][:2]), int(hv["purchase_to"][3:]))
        if frm <= p <= to:
            dl_year = to.year + (1 if hv["fixed_deadline"] < hv["purchase_to"] else 0)
            dl = date(dl_year, int(hv["fixed_deadline"][:2]), int(hv["fixed_deadline"][3:]))
            basis.append("holiday_extension")
            if hv["combine"] == "later_of":
                end = max(end, dl)
            elif hv["combine"] == "replace":
                end = dl
            else:
                end = min(end, dl)
                certainty = "conservative"
                reasons.append("the page does not say how the holiday date combines with the regular window; the earlier date is shown")
    return {"date": end.isoformat(), "certainty": certainty, "basis": basis, "reasons": reasons,
            "final_action": v.get("final_action") or "not stated"}


# ------------------------------------------------------------------------------------------------ change explanations
def affected(previous: dict, new: dict, orders: list[dict]) -> dict:
    """Explain, per order, whether a published change affects it and why (plan p.5: re-evaluate affected orders).

    An order is governed by the version in force on its purchase date. Orders bought before the new version took
    effect keep the previous version; orders bought on or after it are re-evaluated under the new one."""
    d = field_diff(previous, new)
    out = []
    for o in orders:
        pdate = o.get("purchase_date")
        row = {"order_id": o.get("order_id"), "merchant_id": new["merchant_id"], "purchase_date": pdate}
        if o.get("merchant_id") and o["merchant_id"] != new["merchant_id"]:
            out.append({**row, "affected": False, "reason": "different merchant"})
            continue
        if not pdate:
            out.append({**row, "affected": None, "reason": "purchase date missing; cannot tell which version applies",
                        "ask": "Add the purchase date"})
            continue
        if pdate < new["effective_from"]:
            out.append({**row, "affected": False, "governing_version": previous["version"],
                        "reason": f"bought on {pdate}, before version {new['version']} took effect on {new['effective_from']}; "
                                  f"version {previous['version']} still applies"})
            continue
        before, after = window_end(previous, o), window_end(new, o)
        relevant = [c for c in d["changes"] if _relevant(c, o)]
        changed_date = before.get("date") != after.get("date") or before.get("returnable", True) != after.get("returnable", True)
        out.append({**row, "affected": bool(relevant) or changed_date, "governing_version": new["version"],
                    "changed_fields": [c["field"] for c in relevant],
                    "before": before, "after": after,
                    "reason": (f"bought on {pdate}, on or after {new['effective_from']} when version {new['version']} took effect; "
                               + ("changed: " + ", ".join(f"{GROUP_LABELS[c['field']]} ({c['before_status']} -> {c['after_status']})" for c in relevant)
                                  if relevant else "no changed field applies to this order")
                               + (f"; last day {before.get('date')} -> {after.get('date')}" if changed_date else ""))})
    return {"merchant_id": new["merchant_id"], "previous_version": previous["version"], "new_version": new["version"],
            "changed_fields": d["changed_fields"], "orders": out, "rule_version": RULE_VERSION,
            "note": "Dates use a simplified rule for explanation; Return By recomputes the deadline itself."}


def _relevant(change: dict, order: dict) -> bool:
    g = change["field"]
    cat = (order.get("category") or "").lower()
    if g == "category_exceptions":
        cats = {e.get("category") for e in (change["before_value"] or []) + (change["after_value"] or [])}
        return bool(cat) and cat in cats
    if g == "membership_extension":
        return bool(order.get("member_tier"))
    if g == "price_adjustment":
        return bool(order.get("price_dropped"))
    return True


# ------------------------------------------------------------------------------------------------ seller note (plan p.8 step 03)
_NOTE_WINDOW = [
    re.compile(r"(?:returns? (?:are )?accepted|you (?:can|may) return(?: items)?|request a return) within (\d+) days (?:of|from|after) (delivery|purchase|receipt)", re.I),
    re.compile(r"within (\d+) days (?:of|from|after) (delivery|purchase|receipt)", re.I),
]
_NOTE_DAY_AFTER = re.compile(r"(?:starting|beginning|from) the day after (delivery|receipt|purchase)", re.I)


def apply_seller_note(record: dict, note_text: str, order_ref: str = "") -> dict:
    """Overlay a seller's order-specific return note on a third-party scope record.

    Only what the note states verbatim is used; each value carries the exact quote and its range in the note.
    The general record is not changed. If the note gives no start event, the start event stays missing."""
    note = note_text or ""
    found = None
    for rx in _NOTE_WINDOW:
        m = rx.search(note)
        if m:
            found = m
            break
    ev, missing, value = [], [], None
    if found:
        start = {"receipt": "delivery"}.get(found.group(2).lower(), found.group(2).lower())
        sent = _sentence_around(note, found.start(), found.end())
        value = {"days": int(found.group(1)), "start_event": start, "first_day_counts": None, "day_type": None, "final_action": None,
                 "source": "seller_order_note"}
        ev.append({"source": f"seller note{' for order ' + order_ref if order_ref else ''} (provided by the user)",
                   "kind": "seller_claim", "quote": sent[0], "version": order_ref or "order-note", "text_range": [sent[1], sent[2]],
                   "permitted_use": "user_private", "locator": {"field": "return_window"}, "fetched_at": "", "note": "seller claim, not verified by the merchant page"})
        m2 = _NOTE_DAY_AFTER.search(note)
        if m2:
            value["first_day_counts"] = False
            s2 = _sentence_around(note, m2.start(), m2.end())
            if s2[0] != sent[0]:
                ev.append({**ev[0], "quote": s2[0], "text_range": [s2[1], s2[2]]})
        if "request" in sent[0].lower():
            value["final_action"] = "request"
        elif "ship" in sent[0].lower():
            value["final_action"] = "ship"
    else:
        missing.append({"field": "return_window", "reason": "the seller note does not state a return window",
                        "ask": "Ask the seller for the return window and its start event"})
    if value and not value.get("start_event"):
        missing.append({"field": "return_window.start_event", "reason": "the note gives no start event", "ask": "Ask the seller when the window starts"})
    rw_general = record["fields"]["return_window"]
    return {"merchant_id": record["merchant_id"], "version": record["version"], "channel_scope": record["channel_scope"],
            "order_ref": order_ref, "general_rule": {"status": rw_general["status"], "evidence": rw_general.get("evidence", []),
                                                    "note": rw_general.get("note", ""), "summary": summarize("return_window", rw_general)},
            "order_specific": {"status": "stated" if value else "not_stated", "value": value, "evidence": ev,
                               "label": "Seller's order-specific note (seller claim)",
                               "summary": summarize("return_window", {"status": "stated", "value": value}) if value else "The note states no return window"},
            "side_by_side": True, "missing": missing,
            "note": "The order-specific note and the general policy are shown side by side; the general record is unchanged."}


def _sentence_around(text: str, a: int, b: int):
    start = max(text.rfind(".", 0, a), text.rfind("\n", 0, a)) + 1
    while start < len(text) and text[start] == " ":
        start += 1
    end_dot = text.find(".", b)
    end_nl = text.find("\n", b)
    cands = [x for x in (end_dot + 1 if end_dot >= 0 else -1, end_nl if end_nl >= 0 else -1) if x > 0]
    end = min(cands) if cands else len(text)
    return text[start:end].rstrip(), start, start + len(text[start:end].rstrip())


# ------------------------------------------------------------------------------------------------ exports
CSV_COLUMNS = ["merchant_id", "merchant_name", "region", "channel_scope", "version", "effective_from", "effective_to",
               "effective_from_basis", "review_status", "reviewer", "field", "status", "summary", "value_json", "quotes",
               "text_ranges", "source_url", "fetched_at", "snapshot_digest", "permitted_use"]


def to_csv(records: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    for r in records:
        for g in FIELD_GROUPS:
            f = r["fields"][g]
            w.writerow([r["merchant_id"], r["merchant_name"], r.get("region", "US"), " ".join(r.get("channel_scope", [])), r["version"],
                        r.get("effective_from") or "", r.get("effective_to") or "", r.get("effective_from_basis") or "",
                        r.get("review_status"), r.get("reviewer") or "", g, f["status"], summarize(g, f),
                        json.dumps(f.get("value"), sort_keys=True), " | ".join(e.get("quote", "") for e in f.get("evidence", [])),
                        " | ".join(f"{e['text_range'][0]}-{e['text_range'][1]}" for e in f.get("evidence", []) if e.get("text_range")),
                        r.get("source_url") or "", r.get("fetched_at") or "", r.get("snapshot_digest") or "", r.get("permitted_use") or ""])
    return buf.getvalue()


def public_record(r: dict, with_snapshot: bool = False) -> dict:
    out = {k: v for k, v in r.items() if with_snapshot or k != "snapshot_text"}
    return out


def _seasonal(hv: dict, year: int) -> dict:
    fy = year
    ty = fy + (1 if hv["purchase_to"] < hv["purchase_from"] else 0)
    dy = ty + (1 if hv["fixed_deadline"] < hv["purchase_to"] else 0)
    return {"@type": "MerchantReturnPolicySeasonalOverride", "startDate": f"{fy}-{hv['purchase_from']}", "endDate": f"{ty}-{hv['purchase_to']}",
            "returnPolicyCategory": "https://schema.org/MerchantReturnFiniteReturnWindow", "merchantReturnDays": f"{dy}-{hv['fixed_deadline']}"}


# The mapping this exporter actually emits (P5.10, P13.2). It replaces the shorter lines of core SCHEMA_ORG_MAP for the
# two groups schema.org cannot scope by product category on one policy: a policy applies to the offers that link to it
# (Offer.hasMerchantReturnPolicy), so each category gets its own MerchantReturnPolicy node to attach to that category's offers.
SCHEMA_ORG_MAPPING = dict(SCHEMA_ORG_MAP)
SCHEMA_ORG_MAPPING.update({
    "return_window.final_action": "ext:return_window.final_action (schema.org has no term for request / ship / deliver)",
    "category_exceptions": ("one MerchantReturnPolicy per category in x-policybook-category-policies "
                            "(MerchantReturnFiniteReturnWindow + merchantReturnDays), to be linked from that category's offers; "
                            "start event, opened condition, seller, channel, exclusions and final action are ext: fields "
                            "(schema.org has no terms for them)"),
    "non_returnable": ("one MerchantReturnPolicy per category in x-policybook-category-policies with returnPolicyCategory "
                       "MerchantReturnNotPermitted, to be linked from that category's offers; the label, a condition such as "
                       "opened and the stated exceptions are ext: fields"),
    "holiday_extension": "returnPolicySeasonalOverride, one entry per year the dates apply within the version's effective dates",
})


def _season_years(hv: dict, eff_from: str | None, eff_to: str | None, horizon: int = 2) -> list[int]:
    """Every start year whose holiday season overlaps the version's effective dates. An open-ended version lists the
    effective year and the next `horizon` years; later years repeat the same month-day dates (stated in ext:)."""
    start = eff_from or "2026-01-01"
    y0 = int(start[:4])
    y1 = int(eff_to[:4]) if eff_to else y0 + horizon
    years = []
    for y in range(y0 - 1, y1 + 1):
        o = _seasonal(hv, y)
        if o["endDate"] < start:
            continue
        if eff_to and o["startDate"] > eff_to:
            continue
        years.append(y)
    return years


def _category_policy(r: dict, name: str, category: str, ext: list, **terms) -> dict:
    node = {"@type": "MerchantReturnPolicy", "name": f"{r['merchant_name']} return policy: {name}",
            "url": r.get("source_url"), "applicableCountry": r.get("region", "US")}
    node.update(terms)
    node["additionalProperty"] = [{"@type": "PropertyValue", "name": "ext:applies_to_category", "value": category}] + ext
    return node


def _category_policies(r: dict) -> list[dict]:
    f = r["fields"]
    out = []
    ce = f["category_exceptions"]
    if ce["status"] == "stated":
        for e in ce["value"]:
            cat = e.get("category", "")
            ext = [{"@type": "PropertyValue", "name": f"ext:category_exceptions.{k}",
                    "value": json.dumps(e[k], sort_keys=True) if isinstance(e[k], (list, dict)) else e[k]}
                   for k in sorted(e) if k not in ("category", "days")]
            terms = {"returnPolicyCategory": "https://schema.org/MerchantReturnFiniteReturnWindow"}
            if isinstance(e.get("days"), int):
                terms["merchantReturnDays"] = e["days"]
            else:
                terms = {}
            out.append(_category_policy(r, f"{cat} (category exception)", cat, ext, **terms))
    nr = f["non_returnable"]
    if nr["status"] == "stated":
        for e in nr["value"]:
            cats = e.get("categories") or [e.get("label", "")]
            for cat in cats:
                ext = [{"@type": "PropertyValue", "name": "ext:non_returnable.label", "value": e.get("label")}]
                if e.get("condition"):
                    ext.append({"@type": "PropertyValue", "name": "ext:non_returnable.condition", "value": e["condition"]})
                if e.get("exceptions"):
                    ext.append({"@type": "PropertyValue", "name": "ext:non_returnable.exceptions", "value": json.dumps(e["exceptions"], sort_keys=True)})
                out.append(_category_policy(r, f"{cat} (not returnable)", cat, ext,
                                            returnPolicyCategory="https://schema.org/MerchantReturnNotPermitted"))
    return out


def to_schema_org(r: dict) -> dict:
    """MerchantReturnPolicy JSON-LD for the fields that map; everything else as extension properties
    (additionalProperty with an 'ext:' name). Price protection, evidence, version and review status are
    modeled separately as extensions, not squeezed into schema.org terms (plan p.13)."""
    f = r["fields"]
    doc = {"@context": "https://schema.org", "@type": "MerchantReturnPolicy", "name": f"{r['merchant_name']} return policy",
           "url": r.get("source_url"), "applicableCountry": r.get("region", "US")}
    methods = []
    for s in r.get("channel_scope", []):
        ch = s.split(":")[0]
        m = {"online": "https://schema.org/ReturnByMail", "store": "https://schema.org/ReturnInStore"}.get(ch)
        if m and m not in methods:
            methods.append(m)
    if methods:
        doc["returnMethod"] = methods if len(methods) > 1 else methods[0]
    ext = []
    rw = f["return_window"]
    if rw["status"] == "stated":
        doc["returnPolicyCategory"] = "https://schema.org/MerchantReturnFiniteReturnWindow"
        doc["merchantReturnDays"] = rw["value"]["days"]
        for k in ("start_event", "first_day_counts", "day_type", "final_action"):
            ext.append({"@type": "PropertyValue", "name": f"ext:return_window.{k}", "value": rw["value"].get(k)})
    nr = f["non_returnable"]
    if nr["status"] == "stated":
        ext.append({"@type": "PropertyValue", "name": "ext:non_returnable",
                    "value": json.dumps(nr["value"], sort_keys=True),
                    "description": "Also emitted as one MerchantReturnNotPermitted policy per category in x-policybook-category-policies."})
    he = f["holiday_extension"]
    if he["status"] == "stated":
        years = _season_years(he["value"], r.get("effective_from"), r.get("effective_to"))
        overrides = [_seasonal(he["value"], y) for y in years]
        if overrides:
            doc["returnPolicySeasonalOverride"] = overrides   # always a list, one entry per applicable year
        ext.append({"@type": "PropertyValue", "name": "ext:holiday_extension.combine", "value": he["value"]["combine"]})
        ext.append({"@type": "PropertyValue", "name": "ext:holiday_extension.recurs",
                    "value": "yearly on the same month-day dates while this version is current"
                             + ("" if r.get("effective_to") else f"; overrides listed for {years[0]}-{years[-1]}" if years else "")})
    rm = f["refund_method"]
    if rm["status"] == "stated":
        ms = rm["value"]["methods"]
        doc["refundType"] = [{"original_payment": "https://schema.org/FullRefund", "store_credit": "https://schema.org/StoreCreditRefund",
                              "gift_card": "https://schema.org/StoreCreditRefund"}[m] for m in ms]
        if rm["value"].get("processing"):
            ext.append({"@type": "PropertyValue", "name": "ext:refund_method.processing", "value": json.dumps(rm["value"]["processing"], sort_keys=True)})
    fees = f["return_fees"]
    if fees["status"] == "stated":
        v = fees["value"]
        if v.get("mail_shipping") == "free":
            doc["returnFees"] = "https://schema.org/FreeReturn"
        elif v.get("mail_fee"):
            doc["returnFees"] = "https://schema.org/ReturnShippingFees"
            doc["returnShippingFeesAmount"] = {"@type": "MonetaryAmount", "currency": v["mail_fee"]["currency"],
                                               "value": f"{v['mail_fee']['minor'] // 100}.{v['mail_fee']['minor'] % 100:02d}"}
        if v.get("restocking"):
            doc["restockingFee"] = {"@type": "QuantitativeValue", "value": v["restocking"][0]["percent"], "unitCode": "P1",
                                    "description": f"applies to opened {v['restocking'][0]['category']}"}
        if v.get("store"):
            ext.append({"@type": "PropertyValue", "name": "ext:return_fees.store", "value": v["store"]})
    cat_policies = _category_policies(r)
    if cat_policies:
        doc["x-policybook-category-policies"] = cat_policies
    for g in ("category_exceptions", "membership_extension", "price_adjustment"):
        if f[g]["status"] == "stated":
            ext.append({"@type": "PropertyValue", "name": f"ext:{g}", "value": json.dumps(f[g]["value"], sort_keys=True)})
    for g in FIELD_GROUPS:
        ext.append({"@type": "PropertyValue", "name": f"ext:status.{g}", "value": f[g]["status"]})
    ext += [{"@type": "PropertyValue", "name": "ext:version", "value": r["version"]},
            {"@type": "PropertyValue", "name": "ext:effective_from", "value": r.get("effective_from")},
            {"@type": "PropertyValue", "name": "ext:effective_to", "value": r.get("effective_to")},
            {"@type": "PropertyValue", "name": "ext:review_status", "value": r.get("review_status")},
            {"@type": "PropertyValue", "name": "ext:reviewer", "value": r.get("reviewer")},
            {"@type": "PropertyValue", "name": "ext:snapshot_digest", "value": r.get("snapshot_digest")},
            {"@type": "PropertyValue", "name": "ext:fetched_at", "value": r.get("fetched_at")},
            {"@type": "PropertyValue", "name": "ext:evidence",
             "value": json.dumps({g: [{"quote": e["quote"], "text_range": e["text_range"]} for e in f[g].get("evidence", [])] for g in FIELD_GROUPS},
                                 sort_keys=True)}]
    doc["additionalProperty"] = ext
    doc["x-policybook-mapping"] = {"mapped": SCHEMA_ORG_MAPPING, "extension_names_prefix": "ext:",
                                   "note": ("ext: properties are this project's extension fields, not schema.org vocabulary. "
                                            "x-policybook-category-policies holds complete MerchantReturnPolicy nodes, one per "
                                            "category, meant to be linked from that category's offers.")}
    return doc


# ------------------------------------------------------------------------------------------------ validator (plan p.5 developer deliverable)
def _ints(v) -> list[int]:
    if isinstance(v, bool) or v is None:
        return []
    if isinstance(v, int):
        return [v]
    if isinstance(v, dict):
        return [n for k in sorted(v) for n in _ints(v[k])]
    if isinstance(v, list):
        return [n for x in v for n in _ints(x)]
    return []


_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}


def _project(derived, recval):
    """The program's reading cut down to the keys the record uses (records from other builders may carry fewer keys)."""
    if isinstance(recval, dict) and isinstance(derived, dict):
        return {k: derived.get(k) for k in recval}
    if isinstance(recval, list) and isinstance(derived, list):
        keys = {k for e in recval if isinstance(e, dict) for k in e}
        return [{k: e.get(k) for k in keys} if isinstance(e, dict) else e for e in derived]
    return derived


def _value_matches_quotes(group: str, f: dict, text: str) -> str | None:
    """None when the stated value is what its quotes say; otherwise the problem.

    When every quote is a sentence the program's reader knows, the reader re-reads the quotes and the value must equal its
    reading. For sentence forms it does not know (such as the shared demo pages), every non-zero number in the value must
    appear in the quoted text, as digits, money or a number word. Either way a 45 changed to 999 is refused."""
    quotes = [e.get("quote") for e in f.get("evidence", []) if e.get("kind", "policy_snapshot") == "policy_snapshot" and e.get("quote")]
    if not quotes:
        return None
    if all(any(hit[0] == group for hit in extract.classify(q)) for q in quotes):
        derived = extract._derive_from_quotes(group, quotes, text)
        if derived["status"] == "stated":
            if norm_value(group, _project(derived["value"], f.get("value"))) != norm_value(group, f.get("value")):
                return f"{group}: the value does not match what its quotes say"
            return None
    joined = " ".join(quotes)
    for n in _ints(f.get("value")):
        if n == 0:
            continue
        forms = [re.escape(str(n))] + ([re.escape(f"{n // 100}.{n % 100:02d}")] if n >= 100 else [])
        found = any(re.search(r"(?<![\d.])" + x + r"(?![\d])", joined) for x in forms)
        if not found and n in _WORDS:
            found = re.search(r"\b" + _WORDS[n] + r"\b", joined, re.I) is not None
        if not found:
            return f"{group}: the number {n} in the value does not appear in its quotes"
    return None


def validate_record(r: dict, snapshot_lookup=None) -> list[str]:
    """Schema problems plus the refusals: a value without evidence, a value that does not match its quote, a fetch date (or any
    date the page does not state) used as the effective date, and warranty merged into the return/price-adjustment field slots.

    Quotes are always checked against the page text: the record's own snapshot_text (which must hash to snapshot_digest) or,
    for exports that leave the text out, the stored snapshot with that digest (snapshot_lookup(digest) -> text or None).
    A record whose quotes cannot be checked is refused, never waved through."""
    if not isinstance(r, dict):
        return ["record is not an object"]
    out = list(problems(r))
    fields = r.get("fields", {}) if isinstance(r.get("fields"), dict) else {}
    extra = [k for k in fields if k not in FIELD_GROUPS]
    for k in extra:
        out.append(f"field group {k!r} is not one of the 8 groups" + (" (warranty belongs in the separate warranty table)" if "warrant" in k.lower() else ""))
    text = r.get("snapshot_text")
    if text is not None and r.get("snapshot_digest") and digest(text) != r["snapshot_digest"]:
        out.append("snapshot_text does not match snapshot_digest")
    if text is None and snapshot_lookup is not None and r.get("snapshot_digest"):
        text = snapshot_lookup(r["snapshot_digest"])
    needs_text = any(e.get("kind", "policy_snapshot") == "policy_snapshot" for g in FIELD_GROUPS
                     for e in ((fields.get(g) or {}).get("evidence") or []))
    if text is None and (needs_text or r.get("effective_quote")):
        out.append("quotes cannot be checked: the record has no snapshot_text and no stored snapshot has its snapshot_digest")
    for g in FIELD_GROUPS:
        f = fields.get(g) or {}
        if f.get("value") not in (None, {}, []) and not f.get("evidence"):
            out.append(f"{g}: has a value but no evidence")
        if "warrant" in json.dumps(f.get("value"), default=str).lower():
            out.append(f"{g}: warranty terms are merged into this field; put them in the warranty table")
        if f.get("status") not in STATUS:
            continue
        bad_range = False
        for i, e in enumerate(f.get("evidence", [])):
            if text is not None and e.get("text_range"):
                a, b = e["text_range"]
                if text[a:b] != e.get("quote"):
                    out.append(f"{g}: evidence {i} quote is not at its text range in the snapshot")
                    bad_range = True
            elif text is not None and e.get("kind", "policy_snapshot") == "policy_snapshot":
                out.append(f"{g}: evidence {i} has no text range")
                bad_range = True
        if text is not None and not bad_range and f.get("status") == "stated" and f.get("value") is not None:
            why = _value_matches_quotes(g, f, text)
            if why:
                out.append(why)
    basis = r.get("effective_from_basis")
    eff, fetched = r.get("effective_from"), (r.get("fetched_at") or "")[:10]
    if basis == "fetched_at":
        out.append("effective_from may not be taken from the fetch date")
    elif eff and eff == fetched and basis not in ("page_text", "announcement"):
        out.append("effective_from equals the fetch date without a page or announcement basis (fetch date used as effective date)")
    if eff and basis in ("page_text", "announcement"):
        why = _effective_problem(r, text)
        if why:
            out.append(why)
    if r.get("review_status") == "published" and basis not in ("page_text", "announcement"):
        out.append("published without an effective date stated by the page or an announcement")
    if r.get("review_status") == "published" and not r.get("reviewer"):
        out.append("published without a reviewer")
    return sorted(set(out), key=out.index)


_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def _date_forms(iso: str) -> list[str]:
    y, m, d = iso.split("-")
    return [iso, f"{_MONTHS[int(m) - 1]} {int(d)}, {y}", f"{int(m)}/{int(d)}/{y}"]


def _effective_problem(r: dict, text: str | None) -> str | None:
    """The effective date must be the date the page states: the effective_quote sits at its range in the snapshot and states
    exactly effective_from (a fetch date swapped in while the quote says another date is refused). Records without that key
    (the shared demo records) must spell the date out in the snapshot."""
    eff = r.get("effective_from")
    unsupported = "effective_from is not supported by a quote from the page or announcement (fetch date or guess used as effective date)"
    if "effective_quote" in r:
        q = r.get("effective_quote") or {}
        quote = q.get("quote")
        if not quote:
            return unsupported
        if text is None:
            return None     # already refused above: quotes cannot be checked
        if q.get("text_range"):
            a, b = q["text_range"]
            if text[a:b] != quote:
                return unsupported
        elif quote not in text:
            return unsupported
        stated = extract.read_effective(quote).get("effective_from")
        if stated:
            if stated != eff:
                return f"effective_from {eff} does not match the date stated in effective_quote ({stated})"
            return None
        if not any(fm in quote for fm in _date_forms(eff)):
            return f"effective_from {eff} is not the date stated in effective_quote"
        return None
    if text is None:
        return None
    if not any(fm in text for fm in _date_forms(eff)):
        return unsupported
    return None


def validate_records(records, snapshot_lookup=None) -> dict:
    if isinstance(records, dict):
        records = records.get("records", [records]) if "records" in records else [records]
    res = []
    for i, r in enumerate(records or []):
        res.append({"index": i, "merchant_id": (r or {}).get("merchant_id") if isinstance(r, dict) else None,
                    "version": (r or {}).get("version") if isinstance(r, dict) else None, "problems": validate_record(r, snapshot_lookup)})
    bad = [x for x in res if x["problems"]]
    return {"valid": not bad and bool(res), "checked": len(res), "invalid": len(bad), "results": res,
            "rule_version": RULE_VERSION, "empty": not res}


def verify_record_quotes(r: dict) -> list[str]:
    """Every evidence quote is exactly at its range in the snapshot (used by tests and the eval)."""
    bad = []
    text = r.get("snapshot_text") or ""
    for g in FIELD_GROUPS:
        for e in r["fields"][g].get("evidence", []):
            a, b = e["text_range"]
            if text[a:b] != e["quote"]:
                bad.append(f"{r['merchant_id']}/{g}: {e['quote'][:40]}")
    return bad


__all__ = ["affected", "apply_seller_note", "to_csv", "to_schema_org", "validate_record", "validate_records", "window_end",
           "field_view", "summarize", "exceptions", "norm_value", "extract"]
