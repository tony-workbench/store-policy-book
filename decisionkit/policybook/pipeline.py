"""Collection pipeline: store list -> official page -> permitted use -> fetch -> proposal -> rule checks -> record.

Steps (plan p.5):
 1. `dedupe(rows)`: one store per legal entity and per official domain (see DEDUP_RULE).
 2. `confirm_official(row)`: the policy page must be on the store's official domain (or a subdomain of it).
 3. `permitted_use(row)`: the site's terms page decides whether the page may be collected and quoted.
 4. `Fetcher.fetch(url)`: local snapshots stand in for the web (no network in this build). A 404, a timeout
    or a sign-in wall gives status "inaccessible" for every field, never "no".
 5. `process(...)`: the stand-in model proposes field values and quotes from the snapshot; `extract.verify`
    checks each quote verbatim, its character range and the value; failures become `pending_review`.
 6. Effective date only from the page text or an announcement; otherwise basis "unknown" and the record stays
    `pending_review` (the fetch date is never used).
 7. `field_diff(old, new)` gives the field-level changes; `publish(...)` happens only through a review step.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

from decisionkit.core.ids import digest
from decisionkit.core.policy_schema import FIELD_GROUPS, problems
from decisionkit.core.simmodel import SimModel

from . import extract

DATA = Path(__file__).resolve().parent / "data"
RULE_VERSION = "policybook-rules-2026.12.1"
DEDUP_RULE = ("Two rows are the same store when their legal entity names match after removing case, punctuation and "
              "spaces, or when their official domains match after removing case and a leading 'www.'. The first row in "
              "list order is kept; later rows are recorded as aliases.")
SIM_REVIEWER = "sim-reviewer (automated rule checks only; no human reviewer in this build)"
RECORD_PERMITTED_USE = "fictional_demo"


def slug(name: str) -> str:
    return "".join(c.lower() if c.isalnum() else "-" for c in name).strip("-").replace("--", "-")


def _norm_entity(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _norm_domain(s: str) -> str:
    s = (s or "").lower().strip()
    return s[4:] if s.startswith("www.") else s


def load_candidates() -> list[dict]:
    return json.loads((DATA / "candidates.json").read_text())["rows"]


def dedupe(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Apply DEDUP_RULE. Returns (targets, merged) where merged lists {row, kept, rule}."""
    kept, merged = [], []
    by_entity, by_domain = {}, {}
    for row in rows:
        e, d = _norm_entity(row["legal_entity"]), _norm_domain(row["official_domain"])
        hit, rule = None, None
        if e in by_entity:
            hit, rule = by_entity[e], "same_legal_entity"
        elif d in by_domain:
            hit, rule = by_domain[d], "same_official_domain"
        if hit is not None:
            hit.setdefault("aliases", []).append({"name": row["name"], "official_domain": row["official_domain"], "rule": rule})
            merged.append({"row_name": row["name"], "kept": hit["merchant_id"], "rule": rule})
            continue
        t = dict(row)
        t["merchant_id"] = slug(row["name"])
        kept.append(t)
        by_entity[e] = t
        by_domain[d] = t
    return kept, merged


def confirm_official(row: dict) -> dict:
    """Pick the first candidate URL whose host is the official domain or a subdomain of it."""
    dom = _norm_domain(row["official_domain"])
    rejected = []
    for url in row.get("policy_url_candidates", []):
        host = _norm_domain(urlparse(url).hostname or "")
        if urlparse(url).scheme == "https" and (host == dom or host.endswith("." + dom)):
            return {"url": url, "rejected": rejected}
        rejected.append({"url": url, "reason": f"host {host} is not the official domain {dom}"})
    return {"url": None, "rejected": rejected}


def permitted_use(row: dict) -> dict:
    """Read the site's terms page (local snapshot). Unknown terms are not treated as permission."""
    path = row.get("terms_snapshot")
    if not path or not (DATA / path).exists():
        return {"use": "unknown", "quote": None, "source": row.get("terms_url")}
    text = (DATA / path).read_text(encoding="utf-8")
    for line in text.splitlines():
        if "not permitted" in line.lower():
            return {"use": "not_permitted", "quote": line.strip(), "source": row.get("terms_url")}
        if "may be quoted" in line.lower():
            return {"use": "quote_with_link", "quote": line.strip(), "source": row.get("terms_url")}
    return {"use": "unknown", "quote": None, "source": row.get("terms_url")}


class Fetcher:
    """Local stand-in for fetching a page. `overrides` maps a URL to a forced outcome (404, 'timeout', ...)
    so tests can inject a dead page."""

    def __init__(self, overrides: dict | None = None):
        self.log = json.loads((DATA / "fetchlog.json").read_text())["fetches"]
        self.overrides = dict(overrides or {})

    def fetch(self, url: str) -> dict:
        if url in self.overrides:
            o = self.overrides[url]
            o = o if isinstance(o, dict) else {"status": o}
            return {"status": o.get("status"), "fetched_at": o.get("fetched_at", "2026-12-01T00:00:00Z"), "text": o.get("text"),
                    "simulated": True}
        entry = self.log.get(url)
        if entry is None:
            return {"status": "not_found_in_snapshots", "fetched_at": None, "text": None, "simulated": True}
        text = (DATA / entry["snapshot"]).read_text(encoding="utf-8") if entry.get("snapshot") else None
        return {"status": entry["status"], "fetched_at": entry["fetched_at"], "text": text, "simulated": True}


def inaccessible_reason(official: dict, perm: dict, fetch: dict | None) -> str | None:
    if official["url"] is None:
        return "no official policy page confirmed on the store's own domain"
    if perm["use"] == "not_permitted":
        return "the site's terms do not permit automated collection, so the page was not fetched"
    if fetch is None:
        return "not fetched"
    if fetch["status"] != 200:
        return {404: "the page returned 404 (gone)", "timeout": "the fetch timed out",
                "sign_in_required": "the page needs a sign-in"}.get(fetch["status"], f"fetch failed: {fetch['status']}")
    if not fetch.get("text"):
        return "the fetch returned no text"
    return None


def _evidence(text, url, version, fetched_at, quote, rng, group, section=""):
    return {"source": url, "kind": "policy_snapshot", "quote": quote, "version": version, "text_range": rng,
            "permitted_use": RECORD_PERMITTED_USE, "locator": {"url": url, "field": group, "section": section},
            "fetched_at": fetched_at, "note": "fictional merchant page (local snapshot)"}


def checked_fields(proposal: dict, text: str, url: str, version: str, fetched_at: str) -> tuple[dict, list]:
    """Apply the rule checks to a proposal. Returns (fields, check_log)."""
    reference = extract.read_page_cached(text)
    fields, log = {}, []
    props = proposal.get("fields", {}) if isinstance(proposal, dict) else {}
    for g in FIELD_GROUPS:
        prop = props.get(g)
        res = extract.verify_field(g, prop, text, reference["fields"][g])
        evid = [_evidence(text, url, version, fetched_at, q, r, g, extract._section_at(text, r[0])) for q, r in res["located"]]
        if res["ok"]:
            f = {"status": prop["status"], "value": prop.get("value") if prop["status"] == "stated" else None, "evidence": evid}
            if prop["status"] == "conflicting":
                f["readings"] = prop.get("readings")
                f["note"] = "Two passages disagree; both are kept and no value is chosen."
            if prop["status"] == "pending_review":
                f["review_reasons"] = prop.get("review_reasons", [])
        else:
            f = {"status": "pending_review", "value": None, "evidence": evid, "review_reasons": res["reasons"],
                 "proposed": {"status": (prop or {}).get("status"), "value": (prop or {}).get("value")}}
        fields[g] = f
        log.append({"field": g, "ok": res["ok"], "reasons": res["reasons"]})
    return fields, log


def process(row: dict, fetcher: Fetcher | None = None, model: SimModel | None = None, mode: str = "checked") -> dict:
    """Run one store through the pipeline. mode 'checked' applies the rule checks; 'prompt_only' uses the
    stand-in model's proposal as is (for the two-way comparison only; never published)."""
    fetcher = fetcher or Fetcher()
    model = model or SimModel("ok")
    mid = row.get("merchant_id") or slug(row["name"])
    official = confirm_official(row)
    perm = permitted_use(row)
    fetch = fetcher.fetch(official["url"]) if official["url"] and perm["use"] != "not_permitted" else None
    reason = inaccessible_reason(official, perm, fetch)
    text = (fetch or {}).get("text") or ""
    fetched_at = (fetch or {}).get("fetched_at")
    base = {"merchant_id": mid, "merchant_name": row["name"], "region": row.get("region", "US"), "category": row.get("category"),
            "legal_entity": row.get("legal_entity"), "official_domain": row.get("official_domain"), "aliases": row.get("aliases", []),
            "source_url": official["url"], "rejected_urls": official["rejected"], "site_terms": perm,
            "fetch_status": (fetch or {}).get("status", "not_attempted"), "fetched_at": fetched_at}
    if mode == "checked" and reason:
        return {**base, "outcome": "inaccessible", "reason": reason, "record": None, "third_party_record": None, "warranty": None,
                "check_log": []}
    proposal = model.run("policy_extract", extract.read_page_cached(text) if text else extract.read_page(""),
                         extract.model_errors(text, fetched_at or ""), text_for_tokens=text)
    if mode == "prompt_only":
        return {**base, "outcome": "prompt_only", "proposal": proposal, "reason": reason}
    if not isinstance(proposal, dict):
        return {**base, "outcome": "model_failed", "reason": "the stand-in model returned an unusable answer", "record": None,
                "third_party_record": None, "warranty": None, "check_log": []}
    eff = extract.verify_effective(proposal.get("effective"), text)
    effective = eff["effective"]
    version = effective["effective_from"] or f"pending-{fetched_at[:10]}-{digest(text)[7:15]}"
    fields, log = checked_fields(proposal, text, official["url"], version, fetched_at)
    channels = row.get("channels", ["online"])
    third_party = any(e.get("seller") == "third_party" for e in (fields["category_exceptions"].get("value") or []))
    scope = [f"{c}:first_party" for c in channels] if third_party else list(channels)
    rec = {"merchant_id": mid, "merchant_name": row["name"], "region": row.get("region", "US"), "channel_scope": scope,
           "version": version, "effective_from": effective["effective_from"], "effective_to": None,
           "effective_from_basis": effective["basis"], "effective_quote": _eff_evidence(text, official["url"], version, fetched_at, effective),
           "fetched_at": fetched_at, "snapshot_digest": digest(text), "snapshot_text": text, "source_url": official["url"],
           "reviewer": None, "review_status": "pending_review", "permitted_use": RECORD_PERMITTED_USE, "site_terms": perm["use"],
           "category": row.get("category"), "legal_entity": row.get("legal_entity"), "official_domain": row.get("official_domain"),
           "fields": fields, "notes": "Fictional merchant generated for testing; not a real store policy.",
           "review_notes": [r for r in eff["reasons"]], "rule_version": RULE_VERSION}
    if effective.get("page_last_updated"):
        rec["page_last_updated"] = effective["page_last_updated"]
    if effective["basis"] == "unknown":
        rec["review_notes"].append("No effective date on the page; the fetch date is not used. Needs a reviewer to find the effective date.")
    tp = third_party_record(rec) if third_party else None
    w = proposal.get("warranty") or {}
    wref = extract.read_page_cached(text)["warranty"]
    wres = extract.verify_field("warranty", w, text, wref) if w else {"ok": False, "reasons": ["no warranty proposal"], "located": []}
    warranty = {"merchant_id": mid, "version": version, "status": w.get("status") if wres["ok"] else "pending_review",
                "value": w.get("value") if wres["ok"] else None, "source_url": official["url"], "fetched_at": fetched_at,
                "evidence": [_evidence(text, official["url"], version, fetched_at, q, r, "warranty") for q, r in wres["located"]],
                "review_reasons": wres["reasons"], "effective_to": None}
    return {**base, "outcome": "extracted", "reason": None, "record": rec, "third_party_record": tp, "warranty": warranty,
            "check_log": log, "sim": proposal.get("_sim")}


def _eff_evidence(text, url, version, fetched_at, effective):
    q = effective.get("quote")
    r = extract.locate(q, text) if q else None
    return _evidence(text, url, version, fetched_at, q, r, "effective_from") if r else None


def third_party_record(rec: dict) -> dict:
    """Scope record for items sold by independent sellers on a marketplace (plan p.8 step 03)."""
    tp = json.loads(json.dumps(rec))
    tp["channel_scope"] = [s.replace(":first_party", ":third_party") for s in rec["channel_scope"]]
    ce = rec["fields"]["category_exceptions"]
    tp_ev = [e for e in ce.get("evidence", []) if "third-party" in e["quote"]]
    fields = {}
    for g in FIELD_GROUPS:
        fields[g] = {"status": "not_stated", "value": None, "evidence": [],
                     "note": "The marketplace page does not say whether this applies to items sold by independent sellers."}
    fields["return_window"] = {"status": "not_stated", "value": None, "evidence": tp_ev,
                               "note": "Window and start event are set by each seller; ask for the seller's order-specific return note."}
    fields["category_exceptions"] = {"status": "stated", "value": [e for e in ce["value"] if e.get("seller") == "third_party"],
                                     "evidence": tp_ev}
    if rec["fields"]["refund_method"]["status"] == "stated":
        fields["refund_method"] = json.loads(json.dumps(rec["fields"]["refund_method"]))
        fields["refund_method"]["note"] = "Stated for the marketplace as a whole."
    tp["fields"] = fields
    tp["notes"] = "Third-party listings: the seller's order-specific terms govern. " + rec["notes"]
    return tp


# ------------------------------------------------------------------------------------------------ versions
def norm_value(group: str, value):
    """Order-insensitive form of a value, for diffs and for comparing against truth labels."""
    if value is None:
        return None
    if isinstance(value, list):
        return sorted(json.dumps(v, sort_keys=True) for v in value)
    if isinstance(value, dict):
        v = dict(value)
        if "methods" in v:
            v["methods"] = sorted(v["methods"] or [])
        return json.dumps(v, sort_keys=True)
    return json.dumps(value, sort_keys=True)


def field_diff(old: dict | None, new: dict) -> dict:
    """Field-level diff between two versions of one merchant's record."""
    changed, wording = [], []
    for g in FIELD_GROUPS:
        a = (old or {}).get("fields", {}).get(g, {"status": None, "value": None, "evidence": []})
        b = new["fields"][g]
        aq = [e.get("quote") for e in a.get("evidence", [])]
        bq = [e.get("quote") for e in b.get("evidence", [])]
        if a.get("status") != b.get("status") or norm_value(g, a.get("value")) != norm_value(g, b.get("value")):
            changed.append({"field": g, "before_status": a.get("status"), "after_status": b.get("status"),
                            "before_value": a.get("value"), "after_value": b.get("value"), "before_quotes": aq, "after_quotes": bq})
        elif aq != bq:
            wording.append({"field": g, "before_quotes": aq, "after_quotes": bq})
    return {"merchant_id": new["merchant_id"], "from_version": (old or {}).get("version"), "to_version": new["version"],
            "snapshot_changed": (old or {}).get("snapshot_digest") != new.get("snapshot_digest"),
            "changed_fields": [c["field"] for c in changed], "changes": changed, "wording_only": wording}


def publish(record: dict, reviewer: str, previous: dict | None = None, decided_at: str | None = None) -> dict:
    """Review step: a pending record becomes published. Refuses a record with schema problems or no effective date."""
    if record.get("review_status") == "published":
        raise ValueError("already published")
    if not reviewer:
        raise ValueError("a reviewer is required")
    if not record.get("effective_from") or record.get("effective_from_basis") not in ("page_text", "announcement"):
        raise ValueError("cannot publish without an effective date stated by the page or an announcement")
    out = json.loads(json.dumps(record))
    out["review_status"] = "published"
    out["reviewer"] = reviewer
    out["reviewed_at"] = decided_at or out.get("fetched_at")
    bad = problems(out)
    if bad:
        raise ValueError("schema problems: " + "; ".join(bad))
    prev = None
    if previous is not None:
        prev = json.loads(json.dumps(previous))
        if prev["effective_from"] >= out["effective_from"]:
            raise ValueError("the new version must take effect after the previous one")
        prev["effective_to"] = (date.fromisoformat(out["effective_from"]) - timedelta(days=1)).isoformat()
        out["previous_version"] = prev["version"]
    return {"record": out, "previous": prev}
