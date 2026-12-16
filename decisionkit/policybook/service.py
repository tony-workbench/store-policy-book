"""Store Policy Book service: versioned US store return and price-adjustment policies (plan p.5).

Main interface (plan p.9): GET /policies, purpose "look_up_policy"
  query: merchant, region (US), channel (online|store), date (YYYY-MM-DD), seller (first_party|third_party)
  returns: rule version, exceptions, each field group with status, value and sources (quote, URL, fetch time,
  snapshot digest, effective period, reviewer).
Developer endpoints: versions, diff, export (JSON, CSV, JSON-LD), coverage, warranty, validate, subscribe, search,
schema.org, plus the review workflow (ingest a page, publish after review) and change explanations.
"""
from __future__ import annotations

import json
from pathlib import Path
from datetime import date

from decisionkit.core import controls, ledger, outbox, reminders
from decisionkit.core.envelope import Evidence, Missing, Result, verify_quote
from decisionkit.core.ids import new_id, now, now_iso
from decisionkit.core.kit import Endpoint, InputError, Product
from decisionkit.core.policy_schema import FIELD_GROUPS
from decisionkit.core.simmodel import SimModel

from . import engine, pipeline, store
from .pipeline import RULE_VERSION

CHANNELS = ("online", "store")
SELLERS = ("first_party", "third_party")


# ------------------------------------------------------------------------------------------------ helpers
def _date(s: str | None, field: str = "date") -> str:
    if not s:
        return now().date().isoformat()
    try:
        return date.fromisoformat(str(s)).isoformat()
    except ValueError:
        raise InputError(f"{field} must be YYYY-MM-DD") from None


def _one_merchant(query: str) -> tuple[dict | None, list[dict]]:
    found = store.find(query)
    return (found[0] if len(found) == 1 else None), found


def _ensure_source(db, record_or_target: dict):
    """Register the merchant's snapshot as a data source with a maximum age (stale-source drill, plan p.12)."""
    mid = record_or_target["merchant_id"]
    snap = record_or_target.get("fetched_at")
    if not snap:
        return controls.source_status(db, store.source_name(mid))
    name = store.source_name(mid)
    row = db.one("SELECT snapshot_at, version FROM sources WHERE source=?", (name,))
    version = record_or_target.get("version") or "inaccessible"
    if row is None or row["snapshot_at"] < snap:
        controls.register_source(db, name, version, snap, store.MAX_AGE_DAYS,
                                 "one merchant's US return policy page (fictional snapshot)", record_or_target.get("permitted_use", "fictional_demo"))
    return controls.source_status(db, name)


def _evidence(e: dict) -> Evidence:
    return Evidence.from_dict({k: e.get(k) for k in ("source", "kind", "quote", "version", "text_range", "permitted_use", "locator",
                                                       "fetched_at", "note") if k in e})


def _version_summary(records: list[dict]) -> list[dict]:
    out, prev_by_scope = [], {}
    for r in records:
        scope = " ".join(r.get("channel_scope", []))
        prev = prev_by_scope.get(scope)
        d = pipeline.field_diff(prev, r) if prev else None
        out.append({"version": r["version"], "channel_scope": r.get("channel_scope"), "effective_from": r.get("effective_from"),
                    "effective_to": r.get("effective_to"), "effective_from_basis": r.get("effective_from_basis"),
                    "review_status": r.get("review_status"), "reviewer": r.get("reviewer"), "fetched_at": r.get("fetched_at"),
                    "snapshot_digest": r.get("snapshot_digest"), "source_url": r.get("source_url"),
                    "previous_version": prev["version"] if prev else None, "changed_fields": d["changed_fields"] if d else None})
        if r.get("review_status") == "published":
            prev_by_scope[scope] = r
    return out


# ------------------------------------------------------------------------------------------------ GET /policies
def look_up(ctx, p: dict):
    merchant_q = str(p.get("merchant", "")).strip()
    region = (p.get("region") or "US").upper()
    channel = (p.get("channel") or "online").lower()
    seller = (p.get("seller") or "first_party").lower()
    on = _date(p.get("date"))
    if channel not in CHANNELS:
        raise InputError("channel must be online or store")
    if seller not in SELLERS:
        raise InputError("seller must be first_party or third_party")
    query = {"merchant": merchant_q, "region": region, "channel": channel, "date": on, "seller": seller}
    target, found = _one_merchant(merchant_q)
    if target is None:
        sugg = [{"merchant_id": t["merchant_id"], "name": t["name"]} for t in found[:10]]
        return Result("policybook", "needs_input", {"query": query, "status_text": engine.RESULT_TEXT["needs_input"], "suggestions": sugg,
                                                    "fields": []}, RULE_VERSION,
                      missing=[Missing("merchant", "more than one merchant matches" if found else "no merchant in the Policy Book matches",
                                       ask="Pick one of the suggested merchants" if found else "Check the spelling or search the list")])
    mid = target["merchant_id"]
    src_name = store.source_name(mid)
    if not ctx.enabled(f"source:{src_name}") or not ctx.enabled("source:policybook"):
        sw = controls.state(ctx.db, f"source:{src_name}") or controls.state(ctx.db, "source:policybook")
        return Result("policybook", "paused", {"query": query, "merchant_id": mid, "merchant_name": target["name"],
                                               "status_text": engine.RESULT_TEXT["paused"], "fields": [], "switch": sw}, RULE_VERSION,
                      missing=[Missing("policy", f"the data source is switched off: {sw['reason'] if sw else ''}",
                                       ask="Check the merchant's own page, or try again after the operator turns the source back on")],
                      sources=[(src_name, "off")])
    base = {"query": query, "merchant_id": mid, "merchant_name": target["name"], "category": target.get("category"),
            "reused_version": True, "simulated": "Fictional merchants and local snapshots; no live fetch.",
            "coverage_note": store.coverage().get("real_stores", {}).get("statement", "")}
    if target.get("outcome") == "inaccessible":
        _ensure_source(ctx.db, {"merchant_id": mid, "fetched_at": target.get("fetched_at"), "version": "inaccessible"})
        return Result("policybook", "incomplete",
                      {**base, "status_text": engine.RESULT_TEXT["incomplete"], "fields": engine.inaccessible_view(target["reason"], target.get("source_url")),
                       "page": {"source_url": target.get("source_url"), "fetch_status": target.get("fetch_status"), "reason": target["reason"]}},
                      RULE_VERSION,
                      missing=[Missing("policy_page", target["reason"], ask="Open the merchant's own policy page and check it yourself; "
                                                                           "this is not the same as the merchant offering nothing")],
                      sources=[(src_name, "inaccessible")])
    idx = store.catalog(ctx.kit)
    lk = idx.lookup(mid, on, region, channel, seller)
    record, status, missing = lk["record"], None, []
    if record is None:
        drafts = [r for r in store.versions(mid, ctx.kit) if r.get("review_status") != "published"]
        if drafts:
            record = drafts[-1]
            status = "to_confirm"
            missing.append(Missing("effective_from", "the page states no effective date and the fetch date is never used; this draft waits for review",
                                   ask="Check the merchant's page for an effective date, or ask the merchant"))
        else:
            reason = {"no_version": f"no published version was in force on {on}", "no_scope": f"no published version covers {channel} / {seller}",
                      "no_merchant": f"no published version for region {region}"}[lk["status"]]
            return Result("policybook", "incomplete", {**base, "status_text": engine.RESULT_TEXT["incomplete"], "fields": [],
                                                       "lookup": lk["status"], "candidates": lk["candidates"],
                                                       "versions": _version_summary(store.versions(mid, ctx.kit))}, RULE_VERSION,
                          missing=[Missing("policy_version", reason, ask="Pick another date or channel, or check the merchant's page")],
                          sources=[(src_name, "none")])
    src = _ensure_source(ctx.db, record)
    frozen = src["state"] == "stale"
    if frozen:
        frozen_list = controls.freeze_stale(ctx.db, src_name)["frozen"]
    views = [engine.field_view(record, g) for g in FIELD_GROUPS]
    evidence = []
    text = record.get("snapshot_text")
    for v in views:
        for e in v["evidence"]:
            ev = _evidence(e)
            if text is not None and not verify_quote(ev, text):
                raise RuntimeError(f"evidence for {mid}/{v['group']} does not match its snapshot")
            evidence.append(ev)
    if record.get("effective_quote"):
        evidence.append(_evidence(record["effective_quote"]))
    for v in views:
        if v["status"] in ("conflicting", "pending_review"):
            missing.append(Missing(v["group"], v["status_text"], ask="Check the merchant's page or ask the merchant; both passages are shown"
                                   if v["status"] == "conflicting" else "Wait for review or check the merchant's page", blocking=v["group"] == "return_window"))
    rw = record["fields"]["return_window"]
    if seller == "third_party" and rw["status"] != "stated":
        missing.append(Missing("return_window.start_event", "items from independent sellers follow each seller's own terms; the window and start event are not on the platform page",
                               ask="Provide the seller's order-specific return note (POST /policies/seller-note)"))
    elif rw["status"] == "stated" and not rw["value"].get("final_action"):
        missing.append(Missing("return_window.final_action", "the page does not say whether the deadline is for the request, the shipment or the delivery",
                               ask="Treat the earliest action (request) as the safe reading, or ask the merchant", blocking=False))
    if status is None:
        status = "to_confirm" if any(m.blocking for m in missing) else "ok"
    if frozen:
        status = "stale"
    data = {**base, "status_text": engine.RESULT_TEXT[status], "record_version": record["version"], "rule_version_of_record": record.get("rule_version"),
            "channel_scope": record.get("channel_scope"), "effective_from": record.get("effective_from"), "effective_to": record.get("effective_to"),
            "effective_from_basis": record.get("effective_from_basis"), "review_status": record.get("review_status"), "reviewer": record.get("reviewer"),
            "source_url": record.get("source_url"), "fetched_at": record.get("fetched_at"), "snapshot_digest": record.get("snapshot_digest"),
            "permitted_use": record.get("permitted_use"), "site_terms": record.get("site_terms"), "fields": views,
            "exceptions": engine.exceptions(record), "versions": _version_summary(store.versions(mid, ctx.kit)),
            "automatic_conclusions": "frozen: the snapshot is older than its maximum age; the fields are historical evidence only" if frozen else "allowed",
            "source": {k: src.get(k) for k in ("source", "state", "snapshot_at", "max_age_days", "age_days")},
            "summary": f"{record['merchant_name']} {record['version']}"}
    if frozen:
        data["frozen_results"] = frozen_list
    # public policies are reused per version (plan p.9): no model call at lookup time, only a stored-version read
    ctx.cost("storage", 1)
    _lookup_metrics(ctx, status, mid)
    data["cost_note"] = "Answered from the stored, reviewed version; no model call was made for this lookup."
    return Result("policybook", status, data, RULE_VERSION, evidence=evidence, missing=missing,
                  sources=[(src_name, record["version"])], solved=status == "ok")


def _lookup_metrics(ctx, status: str, merchant_id: str):
    """P11.4: a lookup that gives an answer (ok, or to confirm with the reasons) is a completed task; a later lookup in the same
    workspace is a next use. Uses core's ledger.record_metric inside the result's transaction."""
    if status not in ("ok", "to_confirm"):
        return
    rows = ctx.db.query("SELECT checked_at, input_json FROM results WHERE workspace_id=? AND product='policybook' ORDER BY checked_at",
                        (ctx.workspace_id,))
    first = next((r["checked_at"] for r in rows if json.loads(r["input_json"]).get("route") == ["GET", "/policies"]), None)
    ctx.after(lambda conn, res: ledger.record_metric(conn, ctx.workspace_id, "policybook", "completion",
                                                     {"kind": "policy_lookup", "status": status, "merchant_id": merchant_id},
                                                     result_id=res.result_id if res else None))
    if first:
        ctx.after(lambda conn, res: ledger.record_metric(conn, ctx.workspace_id, "policybook", "next_use",
                                                         {"kind": "another_policy_lookup", "first_lookup_at": first},
                                                         result_id=res.result_id if res else None))


# ------------------------------------------------------------------------------------------------ versions, diff, search
def list_versions(ctx, p):
    target, found = _one_merchant(str(p.get("merchant", "")))
    if target is None:
        raise InputError("pick one merchant: " + ", ".join(t["merchant_id"] for t in found[:8]) if found else "no such merchant")
    recs = store.versions(target["merchant_id"], ctx.kit)
    return {"merchant_id": target["merchant_id"], "merchant_name": target["name"], "versions": _version_summary(recs),
            "rule_version": RULE_VERSION, "note": "Old versions stay queryable: use GET /policies with an earlier date."}


def _pick(recs, version, scope=None):
    m = [r for r in recs if r["version"] == version and (scope is None or " ".join(r.get("channel_scope", [])) == scope)]
    if not m:
        raise InputError(f"no version {version}")
    return m[0]


def diff_versions(ctx, p):
    target, _ = _one_merchant(str(p.get("merchant", "")))
    if target is None:
        raise InputError("pick one merchant")
    recs = store.versions(target["merchant_id"], ctx.kit)
    pubs = [r for r in recs if r.get("review_status") == "published"]
    scope = p.get("scope")
    if p.get("to"):
        new = _pick(recs, p["to"], scope)
    else:
        if not pubs:
            raise InputError("no published version")
        new = pubs[-1]
    sc = " ".join(new.get("channel_scope", []))
    if p.get("from"):
        old = _pick(recs, p["from"], sc)
    else:
        earlier = [r for r in pubs if " ".join(r.get("channel_scope", [])) == sc and (r.get("effective_from") or "") < (new.get("effective_from") or "9999")]
        old = earlier[-1] if earlier else None
    d = pipeline.field_diff(old, new)
    for c in d["changes"]:
        c["label"] = engine.GROUP_LABELS[c["field"]]
        c["before_summary"] = engine.summarize(c["field"], {"status": c["before_status"], "value": c["before_value"]}) if c["before_status"] else "none"
        c["after_summary"] = engine.summarize(c["field"], {"status": c["after_status"], "value": c["after_value"]})
    d.update(merchant_name=target["name"], rule_version=RULE_VERSION,
             from_effective=(old or {}).get("effective_from"), to_effective=new.get("effective_from"))
    return d


def search(ctx, p):
    q = str(p.get("q", "") or p.get("merchant", ""))
    found = store.find(q) if q else store.targets()
    return {"query": q, "count": len(found), "merchants": [{"merchant_id": t["merchant_id"], "name": t["name"], "category": t.get("category"),
                                                            "state": t.get("record_state", "published" if t.get("demo") else None),
                                                            "demo": bool(t.get("demo"))} for t in found[:int(p.get("limit") or 200)]]}


# ------------------------------------------------------------------------------------------------ exports
def export(ctx, p):
    fmt = (p.get("format") or "json").lower()
    if fmt not in ("json", "csv", "jsonld"):
        raise InputError("format must be json, csv or jsonld")
    include_pending = str(p.get("include_pending", "")).lower() in ("1", "true", "yes")
    recs = store.all_records(ctx.kit) if include_pending else store.published(ctx.kit)
    if p.get("merchant"):
        target, _ = _one_merchant(str(p["merchant"]))
        if target is None:
            raise InputError("pick one merchant")
        recs = [r for r in recs if r["merchant_id"] == target["merchant_id"]]
    recs = sorted(recs, key=lambda r: (r["merchant_id"], r.get("effective_from") or "", " ".join(r.get("channel_scope", []))))
    if fmt == "csv":
        content, ctype, ext = engine.to_csv(recs), "text/csv", "csv"
    elif fmt == "jsonld":
        content, ctype, ext = json.dumps([engine.to_schema_org(r) for r in recs], indent=1), "application/ld+json", "jsonld"
    else:
        content = json.dumps({"notice": "Fictional demo and test merchants; not real store policies.", "rule_version": RULE_VERSION,
                              "records": [engine.public_record(r, str(p.get("with_snapshot", "")).lower() in ("1", "true")) for r in recs]},
                             indent=1, sort_keys=True)
        ctype, ext = "application/json", "json"
    return {"format": fmt, "content_type": ctype, "filename": f"policybook-{p.get('merchant') or 'all'}.{ext}", "count": len(recs),
            "content": content}


def schema_org(ctx, p):
    target, _ = _one_merchant(str(p.get("merchant", "")))
    if target is None:
        raise InputError("pick one merchant")
    recs = [r for r in store.versions(target["merchant_id"], ctx.kit) if r.get("review_status") == "published"]
    if p.get("version"):
        recs = [r for r in recs if r["version"] == p["version"]]
    return {"merchant_id": target["merchant_id"], "documents": [engine.to_schema_org(r) for r in recs]}


SPOT_CHECK_FILE = Path(__file__).resolve().parents[2] / "evidence" / "policybook" / "spot-check.json"


def evaluation_status(path=None):
    """Read the spot-check evidence. "evaluated" only when the file exists and measured a non-zero number of slots;
    a missing file, an unreadable one or an empty denominator reads "Pending evaluation" with the reason."""
    path = Path(path) if path else SPOT_CHECK_FILE
    if not path.exists():
        return {"status": "Pending evaluation", "reason": "no evaluation file yet (run the Policy Book check script)"}
    try:
        ev = json.loads(path.read_text())
    except ValueError:
        return {"status": "Pending evaluation", "reason": "the evaluation file could not be read"}
    measured = ev.get("measured") or {}
    if not ev.get("denominator") or not measured.get("spot_slots"):
        return {"status": "Pending evaluation", "reason": "the evaluation file measured no field slots (denominator 0)"}
    return {"status": "evaluated", "batch": ev.get("batch"), "denominator": ev["denominator"], "measured": measured,
            "met": ev.get("met"), "sample_source": ev.get("sample_source"), "file": "evidence/policybook/spot-check.json"}


def coverage(ctx, p):
    return {"coverage": store.coverage(), "evaluation": evaluation_status(), "rule_version": RULE_VERSION}


def warranty(ctx, p):
    mid = None
    if p.get("merchant"):
        target, _ = _one_merchant(str(p["merchant"]))
        if target is None:
            raise InputError("pick one merchant")
        mid = target["merchant_id"]
    rows = store.warranty(mid)
    return {"table": "warranty", "rows": rows, "count": len(rows),
            "current": sum(1 for r in rows if not r.get("effective_to")),
            "note": ("Separate from the 8 return and price-adjustment field groups; tells manufacturer and store responsibility apart. "
                     "A row gets a new version when the store's page changes (the old row keeps effective_to); a store whose page "
                     "could not be read has a row marked inaccessible."),
            "responsible_codes": {"manufacturer": "claims go to the manufacturer",
                                  "store_then_manufacturer": "the store repairs or replaces for a stated period, then the manufacturer",
                                  "manufacturer_only_store_declines": "the store handles no warranty claims"}}


def validate(ctx, p):
    recs = p.get("records")
    if recs is None and p.get("record") is not None:
        recs = [p["record"]]
    if recs is None:
        raise InputError("send records: [...] or record: {...}")
    out = engine.validate_records(recs, store.snapshot_lookup(ctx.kit))
    out["quote_check"] = ("every quote and the effective date are checked against the page text: the record's snapshot_text, or the "
                          "stored snapshot with its snapshot_digest when an export leaves the text out")
    if out["empty"]:
        out["valid"] = False
        out["problem"] = "no records to check: an empty file never passes"
    return out


# ------------------------------------------------------------------------------------------------ subscriptions
WEBHOOK_MAX_ATTEMPTS = 5
WEBHOOK_TIMEOUT_S = 3
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def _check_webhook_url(url: str) -> str:
    """Webhook delivery is simulated in this build: only a local URL is accepted (no outside network)."""
    from urllib.parse import urlparse
    u = urlparse(url)
    if u.scheme not in ("http", "https") or (u.hostname or "") not in LOCAL_HOSTS:
        raise InputError("webhook_url must be a local http(s) address (127.0.0.1, localhost or ::1) in this build: "
                         "webhook delivery is simulated and never leaves this machine")
    return url


def subscribe(ctx, p):
    import secrets
    raw = p.get("merchants", "*")
    items = raw if isinstance(raw, list) else [x.strip() for x in str(raw).split(",") if x.strip()]
    mids = []
    for it in items:
        if it == "*":
            mids.append("*")
            continue
        t, found = _one_merchant(it)
        if t is None:
            raise InputError(f"unknown or ambiguous merchant: {it}")
        mids.append(t["merchant_id"])
    webhook = None
    if p.get("webhook_url"):
        webhook = {"url": _check_webhook_url(str(p["webhook_url"])), "secret": secrets.token_hex(16)}
    body = {"merchants": sorted(set(mids)), "account_id": ctx.account_id, "created_at": now_iso(),
            "delivery": ["in-app to-do"] + (["webhook (simulated, local URL)"] if webhook else [])}
    if webhook:
        body["webhook"] = webhook
    with ctx.db.tx() as c:
        rid, created = ctx.save_record(c, "subscription", body, dedup_key="policy-changes")
    out = {"subscription_id": rid, "created": created, "merchants": sorted(set(mids)), "delivery": body["delivery"],
           "note": "Each published change or withdrawal becomes an in-app to-do"
                   + ("; it is also POSTed as JSON to your webhook, retried up to 5 times with backoff, each attempt logged "
                      "(GET /policies/webhook-deliveries). Webhook delivery is simulated: only local URLs are accepted." if webhook else
                      ". Add webhook_url (a local URL in this build) for a webhook delivery as well. Email is not part of this build.")}
    if webhook:
        out["webhook"] = {"url": webhook["url"], "secret": webhook["secret"],
                          "signature": "header X-Policybook-Signature: sha256=HMAC-SHA256(secret, request body); the secret is shown once"}
    return out


def _public_subscription(body: dict) -> dict:
    out = dict(body)
    if out.get("webhook"):
        out["webhook"] = {"url": out["webhook"]["url"]}
    return out


def subscriptions(ctx, p):
    return {"subscriptions": [{"record_id": r["record_id"], **_public_subscription(r["body"])} for r in ctx.records("subscription")]}


def webhook_deliveries(ctx, p):
    rows = [{"record_id": r["record_id"], **r["body"]} for r in ctx.records("webhook_delivery")]
    return {"deliveries": rows, "count": len(rows), "max_attempts": WEBHOOK_MAX_ATTEMPTS,
            "note": "Simulated webhook delivery to local URLs; every attempt is logged with its HTTP status or error."}


def unsubscribe(ctx, p):
    with ctx.db.tx() as c:
        n = c.execute("UPDATE records SET state='deleted', updated_at=? WHERE workspace_id=? AND product='policybook' AND kind='subscription'",
                      (now_iso(), ctx.workspace_id)).rowcount
    return {"unsubscribed": n}


def notify_subscribers(db, ev):
    """policy.published / policy.withdrawn -> one in-app to-do per subscriber (plan p.5 change subscription, p.12 rollback),
    plus a webhook delivery job for subscribers who registered a webhook URL."""
    pl = ev["payload"]
    rows = db.query("SELECT record_id, workspace_id, body_json FROM records WHERE product='policybook' AND kind='subscription' AND state='current'")
    with db.tx() as c:
        for r in rows:
            body = json.loads(r["body_json"])
            if not ("*" in body["merchants"] or pl["merchant_id"] in body["merchants"]):
                continue
            if ev["type"] == "policy.withdrawn":
                reminders.upsert_todo(c, r["workspace_id"], "policybook", f"policy-withdrawn:{pl['merchant_id']}:{pl['version']}",
                                      f"Policy version withdrawn: {pl['merchant_id']} version {pl['version']}",
                                      f"Reason: {pl.get('reason')}. Version {pl.get('restored_version') or 'none'} applies again; recheck answers based on {pl['version']}.",
                                      "View the store", f"/policybook/?merchant={pl['merchant_id']}", "today")
            else:
                reminders.upsert_todo(c, r["workspace_id"], "policybook", f"policy:{pl['merchant_id']}:{pl['version']}",
                                      f"Policy changed: {pl['merchant_id']} version {pl['version']}",
                                      f"Changed fields: {', '.join(pl.get('changed_fields') or []) or 'none'}; takes effect {pl.get('effective_from')}.",
                                      "View the change", f"/policybook/?merchant={pl['merchant_id']}&diff={pl['version']}", "today")
            if body.get("webhook"):
                key = f"{ev['event_id']}:{r['record_id']}"
                if c.execute("SELECT 1 FROM records WHERE workspace_id=? AND product='policybook' AND kind='webhook_delivery' AND dedup_key=?",
                             (r["workspace_id"], key)).fetchone():
                    continue
                did = new_id("whd")
                delivery = {"delivery_id": did, "subscription_id": r["record_id"], "url": body["webhook"]["url"], "event_type": ev["type"],
                            "event_id": ev["event_id"], "payload": pl, "state": "pending", "attempts": [], "created_at": now_iso(),
                            "simulated": "local URL only in this build"}
                c.execute("INSERT INTO records VALUES (?,?,?,?,?,1,'current',?,?,?)",
                          (did, r["workspace_id"], "policybook", "webhook_delivery", json.dumps(delivery, sort_keys=True), now_iso(), now_iso(), key))
                outbox.emit(c, r["workspace_id"], "policybook.webhook_due", {"delivery_id": did}, event_id=f"{did}-1")


def _post_webhook(url: str, secret: str, body: bytes, headers: dict) -> int:
    import hashlib
    import hmac
    import urllib.request
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={**headers, "Content-Type": "application/json", "X-Policybook-Signature": sig})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # local URL only: never through a proxy
    with opener.open(req, timeout=WEBHOOK_TIMEOUT_S) as resp:
        return resp.status


def deliver_webhook(db, ev):
    """Outbox job: POST one delivery to its local webhook URL. Each attempt is logged on the delivery record; a failure
    schedules the next attempt with backoff (2, 4, 8, 16 s) until WEBHOOK_MAX_ATTEMPTS, then the delivery is marked failed and
    the subscriber gets a to-do. The job never raises, so the log of a failed attempt is kept."""
    import urllib.error
    from datetime import timedelta
    from decisionkit.core.ids import now
    did = ev["payload"]["delivery_id"]
    row = db.one("SELECT record_id, workspace_id, body_json FROM records WHERE record_id=? AND kind='webhook_delivery'", (did,))
    if row is None:
        return
    d = json.loads(row["body_json"])
    if d["state"] in ("delivered", "failed"):
        return
    sub = db.one("SELECT body_json, state FROM records WHERE record_id=?", (d["subscription_id"],))
    sub_body = json.loads(sub["body_json"]) if sub else {}
    n = len(d["attempts"]) + 1
    attempt = {"attempt": n, "at": now_iso()}
    if not sub or sub["state"] != "current" or not sub_body.get("webhook"):
        attempt["error"] = "subscription removed; not sent"
        d["state"] = "cancelled"
    else:
        body = json.dumps({"type": d["event_type"], "event_id": d["event_id"], "delivery_id": did, "attempt": n, "payload": d["payload"]},
                          sort_keys=True).encode()
        try:
            code = _post_webhook(d["url"], sub_body["webhook"]["secret"], body,
                                 {"X-Policybook-Event": d["event_type"], "X-Policybook-Delivery": did})
            attempt["status"] = code
        except urllib.error.HTTPError as exc:
            with exc:
                attempt["status"] = exc.code
        except Exception as exc:  # noqa: BLE001 - connection refused, timeout: logged and retried
            attempt["error"] = f"{type(exc).__name__}: {exc}"[:200]
        ok = 200 <= int(attempt.get("status") or 0) < 300
        d["state"] = "delivered" if ok else ("failed" if n >= WEBHOOK_MAX_ATTEMPTS else "retrying")
    d["attempts"].append(attempt)
    with db.tx() as c:
        c.execute("UPDATE records SET body_json=?, version=version+1, updated_at=? WHERE record_id=?",
                  (json.dumps(d, sort_keys=True), now_iso(), did))
        if d["state"] == "retrying":
            eid = outbox.emit(c, row["workspace_id"], "policybook.webhook_due", {"delivery_id": did}, event_id=f"{did}-{n + 1}")
            nxt = (now() + timedelta(seconds=2 ** n)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            c.execute("UPDATE events SET next_at=? WHERE event_id=?", (nxt, eid))
        elif d["state"] == "failed":
            reminders.upsert_todo(c, row["workspace_id"], "policybook", f"webhook-failed:{did}",
                                  f"Policy change webhook failed after {n} attempts",
                                  f"{d['event_type']} for {d['payload'].get('merchant_id')} version {d['payload'].get('version')} could not be delivered "
                                  f"to {d['url']}. The in-app to-do was still created.", "View deliveries", "/policybook/#subscribe", "today")


# ------------------------------------------------------------------------------------------------ review workflow
def _put_runtime(conn, rec: dict):
    key = f"{rec['merchant_id']}|{rec['version']}|{' '.join(rec.get('channel_scope', []))}"
    row = conn.execute("SELECT record_id FROM records WHERE workspace_id=? AND product='policybook' AND kind='policy_version' AND dedup_key=?",
                       (store.CATALOG_WS, key)).fetchone()
    body = json.dumps(rec, sort_keys=True, default=str)
    if row:
        conn.execute("UPDATE records SET body_json=?, version=version+1, updated_at=?, state='current' WHERE record_id=?", (body, now_iso(), row["record_id"]))
    else:
        conn.execute("INSERT INTO records VALUES (?,?,?,?,?,1,'current',?,?,?)",
                     (new_id("rec"), store.CATALOG_WS, "policybook", "policy_version", body, now_iso(), now_iso(), key))


def _rename_version(rec: dict, version: str) -> dict:
    out = json.loads(json.dumps(rec))
    out["version"] = version
    for g in FIELD_GROUPS:
        for e in out["fields"][g].get("evidence", []):
            e["version"] = version
    if out.get("effective_quote"):
        out["effective_quote"]["version"] = version
    return out


def ingest(ctx, p):
    """A reviewer brings a newly fetched page. The pipeline makes a pending_review draft and a field diff; nothing is published."""
    target, _ = _one_merchant(str(p.get("merchant", "")))
    if target is None:
        raise InputError("pick one merchant")
    rows = [t for t in pipeline.dedupe(pipeline.load_candidates())[0] if t["merchant_id"] == target["merchant_id"]]
    row = rows[0] if rows else {"name": target["name"], "merchant_id": target["merchant_id"], "official_domain": (target.get("source_url") or "").split("/")[2] if target.get("source_url") else "",
                                "policy_url_candidates": [target.get("source_url")], "channels": ["online", "store"], "legal_entity": target["name"]}
    url = p.get("source_url") or target.get("source_url")
    if url:
        row = dict(row, policy_url_candidates=[url])
    status = p.get("fetch_status", 200)
    try:
        status = int(status)
    except (TypeError, ValueError):
        pass
    if status == 200 and not str(p.get("snapshot_text") or "").strip():
        raise InputError("missing input: snapshot_text (send fetch_status 404 or timeout for a page that could not be fetched)")
    fetched_at = p.get("fetched_at") or now_iso()
    fetcher = pipeline.Fetcher({url: {"status": status, "fetched_at": fetched_at, "text": p.get("snapshot_text")}})
    out = pipeline.process(row, fetcher, ctx.model if p.get("use_model_mode") else SimModel("ok"))
    if out["record"] is None:
        return {"merchant_id": target["merchant_id"], "outcome": "inaccessible", "reason": out["reason"],
                "fields": {g: "inaccessible" for g in FIELD_GROUPS}, "published": False,
                "note": "An unreachable page is recorded as inaccessible for every field, never as 'no'."}
    drafts = [out["record"]] + ([out["third_party_record"]] if out["third_party_record"] else [])
    result = []
    with ctx.db.tx() as c:
        existing = store.versions(target["merchant_id"], ctx.kit)
        for d in drafts:
            pubs = [r for r in existing if r.get("review_status") == "published"
                    and r.get("channel_scope") == d["channel_scope"] and not r.get("effective_to")]
            prev = pubs[-1] if pubs else None
            diff = pipeline.field_diff(prev, d)
            if any(r["version"] == d["version"] and r.get("channel_scope") == d["channel_scope"] for r in existing):
                d = _rename_version(d, f"{d['version']}~draft-{d['snapshot_digest'][7:15]}")
            d = dict(d, ingested_by=ctx.account_id, ingested_at=now_iso(), proposed_diff=diff["changed_fields"])
            _put_runtime(c, d)
            controls.audit(c, ctx.account_id or "anonymous", "policy_ingested", {"merchant_id": d["merchant_id"], "version": d["version"],
                                                                                 "changed_fields": diff["changed_fields"]})
            result.append({"version": d["version"], "channel_scope": d["channel_scope"], "review_status": d["review_status"],
                           "effective_from": d["effective_from"], "effective_from_basis": d["effective_from_basis"],
                           "diff": diff, "check_log": out["check_log"], "review_notes": d.get("review_notes", [])})
    return {"merchant_id": target["merchant_id"], "outcome": "draft", "published": False, "drafts": result,
            "next": "An account with the reviewer role publishes with POST /policies/review {merchant, version, decision: publish}; "
                    "the reviewer is recorded from that account's session."}


def review(ctx, p):
    target, _ = _one_merchant(str(p.get("merchant", "")))
    if target is None:
        raise InputError("pick one merchant")
    decision = p.get("decision")
    if decision not in ("publish", "reject", "withdraw"):
        raise InputError("decision must be publish, reject or withdraw")
    handle = store.reviewer_handle(ctx.db, ctx.account_id)
    if handle is None:
        raise PermissionError("publishing, rejecting or withdrawing a policy version needs the reviewer role; an operator grants it "
                              "with: python3 -m decisionkit.policybook grant-reviewer HANDLE")
    # the reviewer is the signed-in account holding the role; a name typed into the request is never recorded
    reviewer = f"{handle} (account {ctx.account_id})"
    recs = store.versions(target["merchant_id"], ctx.kit)
    if decision == "withdraw":
        return _withdraw(ctx, target, recs, p, reviewer)
    drafts = [r for r in recs if r["version"] == p.get("version") and r.get("review_status") == "pending_review"]
    if p.get("scope"):
        drafts = [d for d in drafts if " ".join(d.get("channel_scope", [])) == p["scope"]]
    if not drafts:
        raise InputError(f"no pending draft {p.get('version')} for {target['merchant_id']}")
    if decision == "reject":
        with ctx.db.tx() as c:
            for d in drafts:
                _put_runtime(c, dict(d, review_status="rejected", reviewer=reviewer, reviewed_at=now_iso()))
                controls.audit(c, ctx.account_id, "policy_rejected", {"merchant_id": d["merchant_id"], "version": d["version"], "reviewer": reviewer})
        return {"merchant_id": target["merchant_id"], "version": p["version"], "decision": "rejected", "reviewer": reviewer}
    published, events = [], []
    with ctx.db.tx() as c:
        for d in drafts:
            pubs = [r for r in recs if r.get("review_status") == "published" and r.get("channel_scope") == d["channel_scope"] and not r.get("effective_to")]
            prev = pubs[-1] if pubs else None
            diff = pipeline.field_diff(prev, d)
            if prev is not None and not diff["changed_fields"]:
                _put_runtime(c, dict(d, review_status="rechecked_no_field_change", reviewer=reviewer, reviewed_at=now_iso()))
                published.append({"version": d["version"], "channel_scope": d["channel_scope"], "decision": "no_new_version",
                                  "reason": "no field changed"})
                continue
            final = d["effective_from"] or d["version"]
            if any(r["version"] == final and r.get("channel_scope") == d["channel_scope"] and r.get("review_status") == "published" for r in recs):
                raise InputError("a version with this effective date is already published; the page must state a new effective date")
            _put_runtime(c, dict(d, review_status="superseded_draft"))
            d = _rename_version(d, final)
            try:
                out = pipeline.publish(d, reviewer, previous=prev, decided_at=now_iso())
            except ValueError as exc:
                raise InputError(f"cannot publish: {exc}") from exc
            if out["previous"] is not None:
                _put_runtime(c, out["previous"])
            _put_runtime(c, out["record"])
            payload = {"merchant_id": d["merchant_id"], "version": d["version"], "previous_version": prev["version"] if prev else None,
                       "effective_from": d["effective_from"], "changed_fields": diff["changed_fields"],
                       "channel_scope": d["channel_scope"]}
            events.append(outbox.emit(c, None, "policy.published", payload))
            controls.audit(c, ctx.account_id, "policy_published", {**payload, "reviewer": reviewer})
            published.append({"version": d["version"], "channel_scope": d["channel_scope"], "decision": "published",
                              "previous_version": payload["previous_version"], "changed_fields": diff["changed_fields"]})
    return {"merchant_id": target["merchant_id"], "results": published, "events": events, "reviewer": reviewer,
            "note": "policy.published events are queued in the same transaction; subscribers and Return By re-evaluate from them."}


def _withdraw(ctx, target, recs, p, reviewer):
    """Roll back a published version found to be wrong (plan p.12 E: roll back a version and notify affected users).
    The withdrawn version stays queryable as history; the version before it applies again."""
    reason = str(p.get("reason") or "").strip()
    if not reason:
        raise InputError("missing input: reason (why the version is withdrawn)")
    live = [r for r in recs if r["version"] == p.get("version") and r.get("review_status") == "published"]
    if p.get("scope"):
        live = [r for r in live if " ".join(r.get("channel_scope", [])) == p["scope"]]
    if not live:
        raise InputError(f"no published version {p.get('version')} for {target['merchant_id']}")
    out, events = [], []
    with ctx.db.tx() as c:
        for w in live:
            prev = [r for r in recs if r.get("review_status") == "published" and r.get("channel_scope") == w["channel_scope"]
                    and r["version"] != w["version"] and (r.get("effective_from") or "") < (w.get("effective_from") or "")]
            prev = sorted(prev, key=lambda r: r["effective_from"])[-1] if prev else None
            _put_runtime(c, dict(w, review_status="withdrawn", withdrawn_by=reviewer,
                                 withdrawn_at=now_iso(), withdraw_reason=reason))
            if prev is not None:
                _put_runtime(c, dict(prev, effective_to=w.get("effective_to")))
            payload = {"merchant_id": w["merchant_id"], "version": w["version"], "restored_version": prev["version"] if prev else None,
                       "reason": reason, "channel_scope": w["channel_scope"]}
            events.append(outbox.emit(c, None, "policy.withdrawn", payload))
            controls.audit(c, ctx.account_id, "policy_withdrawn", {**payload, "reviewer": reviewer})
            out.append({"version": w["version"], "channel_scope": w["channel_scope"], "decision": "withdrawn",
                        "restored_version": payload["restored_version"]})
    return {"merchant_id": target["merchant_id"], "results": out, "events": events, "reviewer": reviewer,
            "note": "Withdrawn versions stay in the history; subscribers get a to-do; Return By re-evaluates from policy.withdrawn."}


# ------------------------------------------------------------------------------------------------ change explanation, seller note
def explain_change(ctx, p):
    target, _ = _one_merchant(str(p.get("merchant", "")))
    if target is None:
        raise InputError("pick one merchant")
    recs = store.versions(target["merchant_id"], ctx.kit)
    orders = p.get("orders") or []
    if not isinstance(orders, list) or not orders:
        raise InputError("send orders: a list of {order_id, purchase_date, delivery_date, category, member_tier}")
    scope = p.get("scope")
    prev = _pick(recs, p.get("previous_version"), scope)
    new = _pick(recs, p.get("new_version"), " ".join(prev.get("channel_scope", [])))
    out = engine.affected(prev, new, orders)
    evidence = []
    for c in pipeline.field_diff(prev, new)["changes"]:
        for rec, side in ((prev, "before"), (new, "after")):
            for e in rec["fields"][c["field"]].get("evidence", []):
                ev = _evidence(dict(e, note=f"{side}: {c['field']}"))
                evidence.append(ev)
    missing = [Missing(f"orders.{o['order_id']}", o["reason"], ask=o.get("ask", "")) for o in out["orders"] if o.get("affected") is None]
    n_aff = sum(1 for o in out["orders"] if o.get("affected"))
    return Result("policybook", "ok" if not missing else "to_confirm", {**out, "affected_count": n_aff, "summary": f"{n_aff} of {len(orders)} orders affected"},
                  RULE_VERSION, evidence=evidence, missing=missing, sources=[(store.source_name(target["merchant_id"]), new["version"])])


def _seller_note_samples():
    """Fictional seller notes a user can send by name ({"sample": "loop-15-days"}), also while only samples are allowed."""
    from decisionkit.shared.case_a import CASE_A_SELLER_NOTE
    return {
        "loop-15-days": {"merchant": "loop-market", "channel": "online", "date": "2026-11-27", "order_ref": "LM-1",
                         "note_text": "Returns accepted within 15 days of receipt."},
        "loop-30-days": {"merchant": "loop-market", "channel": "online", "date": "2026-11-28", "order_ref": "LM-2",
                         "note_text": "Returns accepted within 30 days of receipt."},
        "case-a-coffee-machine": {"merchant": "loop-market", "channel": "online", "date": "2026-12-05", "order_ref": "LM-55120",
                                  "note_text": CASE_A_SELLER_NOTE},
    }


def seller_note(ctx, p):
    target, _ = _one_merchant(str(p.get("merchant", "")))
    if target is None:
        raise InputError("pick one merchant")
    on = _date(p.get("date"))
    channel = (p.get("channel") or "online").lower()
    lk = store.catalog(ctx.kit).lookup(target["merchant_id"], on, "US", channel, "third_party")
    if lk["record"] is None:
        raise InputError("this merchant has no published third-party policy scope on that date")
    note = str(p.get("note_text") or "")
    if not note.strip():
        raise InputError("missing input: note_text")
    out = engine.apply_seller_note(lk["record"], note, str(p.get("order_ref") or ""))
    evidence = [_evidence(e) for e in out["general_rule"]["evidence"]]
    for e in out["order_specific"]["evidence"]:
        ev = _evidence(e)
        if not verify_quote(ev, note):
            raise RuntimeError("seller note quote does not match the note")
        evidence.append(ev)
    missing = [Missing(m["field"], m["reason"], ask=m["ask"]) for m in out["missing"]]
    status = "to_confirm" if missing else "ok"
    return Result("policybook", status, {**out, "status_text": "Order-specific note applied; general policy shown beside it" if not missing
                                         else "Seller note read; something is still missing", "merchant_name": target["name"]},
                  RULE_VERSION, evidence=evidence, missing=missing, sources=[(store.source_name(target["merchant_id"]), lk["record"]["version"])])


def stale_drill(kit, merchant_id: str) -> dict:
    """Drill (plan p.12): when a merchant's snapshot is older than its maximum age, freeze automatic conclusions that
    relied on it, keep historical evidence and list the affected results (any product that listed the source)."""
    name = store.source_name(merchant_id)
    st = controls.source_status(kit.db, name)
    if st["state"] not in ("stale", "off"):
        return {"source": name, "state": st["state"], "frozen": [], "note": "source is fresh; nothing frozen"}
    out = controls.freeze_stale(kit.db, name)
    return {"source": name, "state": st["state"], "frozen": out["frozen"], "history_kept": True}


def _setup(kit):
    return None


PRODUCT = Product(
    name="policybook", title="Store Policy Book", rule_version=RULE_VERSION,
    endpoints=[
        Endpoint("GET", "/policies", look_up, "look_up_policy", required=("merchant",),
                 public_doc="Look up the policy version in force for a merchant, region, channel, date and seller"),
        Endpoint("GET", "/policies/versions", list_versions, "list_policy_versions", required=("merchant",), returns_result=False,
                 public_doc="List every version of a merchant's policy"),
        Endpoint("GET", "/policies/diff", diff_versions, "compare_policy_versions", required=("merchant",), returns_result=False,
                 public_doc="Field-level diff between two versions"),
        Endpoint("GET", "/policies/search", search, "search_merchants", returns_result=False, public_doc="Search merchants by name"),
        Endpoint("GET", "/policies/export", export, "export_policies", returns_result=False, public_doc="Download JSON, CSV or JSON-LD"),
        Endpoint("GET", "/policies/schemaorg", schema_org, "export_schema_org", required=("merchant",), returns_result=False,
                 public_doc="schema.org MerchantReturnPolicy JSON-LD with extension fields"),
        Endpoint("GET", "/policies/coverage", coverage, "view_policy_coverage", returns_result=False, public_doc="Coverage and gaps"),
        Endpoint("GET", "/policies/warranty", warranty, "view_warranty", returns_result=False, public_doc="Separate warranty table"),
        Endpoint("POST", "/policies/validate", validate, "validate_policy_records", returns_result=False,
                 public_doc="Check policy records against the schema and the evidence rules"),
        Endpoint("POST", "/policies/subscribe", subscribe, "subscribe_policy_changes", needs_account=True, returns_result=False,
                 public_doc="subscribe to policy changes (in-app to-do; optional webhook_url, local only in this build)"),
        Endpoint("GET", "/policies/subscriptions", subscriptions, "list_policy_subscriptions", needs_account=True, returns_result=False,
                 public_doc="list your policy change subscriptions"),
        Endpoint("GET", "/policies/webhook-deliveries", webhook_deliveries, "list_policy_webhook_deliveries", needs_account=True,
                 returns_result=False, public_doc="list webhook deliveries and every attempt (simulated, local URLs)"),
        Endpoint("POST", "/policies/unsubscribe", unsubscribe, "unsubscribe_policy_changes", needs_account=True, returns_result=False,
                 public_doc="stop policy change notifications"),
        Endpoint("POST", "/policies/ingest", ingest, "ingest_policy_snapshot", needs_account=True, required=("merchant",),
                 returns_result=False, public_doc="bring a newly fetched policy page for review"),
        Endpoint("POST", "/policies/review", review, "review_policy_version", needs_account=True, required=("merchant", "version", "decision"),
                 returns_result=False, public_doc="publish, reject or withdraw a policy version (reviewer role)"),
        Endpoint("POST", "/policies/affected", explain_change, "explain_policy_change", required=("merchant", "previous_version", "new_version", "orders"),
                 public_doc="Explain which orders a policy change affects and why"),
        Endpoint("POST", "/policies/seller-note", seller_note, "apply_seller_note", required=("merchant", "note_text"), samples=_seller_note_samples,
                 public_doc="Apply a seller's order-specific return note to a third-party listing"),
    ],
    setup=_setup,
    event_handlers={"policy.published": [("policybook.notify_subscribers", notify_subscribers)],
                    "policy.withdrawn": [("policybook.notify_subscribers", notify_subscribers)],
                    "policybook.webhook_due": [("policybook.deliver_webhook", deliver_webhook)]},
)
