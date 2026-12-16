"""The published Store Policy Book: the shared demo records plus the fictional 150-store catalog, and versions
published at run time through the review step.

`catalog()` is the entry point other products import (Return By): it returns a PolicyIndex of every published
record. Public policies are reused by version (plan p.9 cost control): the catalog file is read once per process
and a lookup never re-extracts a page.
"""
from __future__ import annotations

import json
from pathlib import Path

from decisionkit.shared.policies import PolicyIndex, load_demo

DATA = Path(__file__).resolve().parent / "data"
CATALOG_FILE = DATA / "catalog.json"
CATALOG_WS = "catalog:policybook"      # records table scope for versions published at run time
MAX_AGE_DAYS = 30                       # a snapshot older than this is a stale source (plan p.12 drill)
_cache: dict = {}


def source_name(merchant_id: str) -> str:
    """Name under core.controls sources; products that rely on a policy record should list it in Result.sources."""
    return f"policybook:{merchant_id}"


def load() -> dict:
    """The built catalog file (see build.py). Cached per process by file modification time."""
    if not CATALOG_FILE.exists():
        return {"records": [], "pending": [], "targets": [], "warranty": [], "coverage": {}, "review_log": [], "changes": [], "merged": []}
    mtime = CATALOG_FILE.stat().st_mtime
    if _cache.get("mtime") != mtime:
        _cache["data"] = json.loads(CATALOG_FILE.read_text())
        _cache["mtime"] = mtime
    return _cache["data"]


def demo_records() -> list[dict]:
    return load_demo()


def runtime_records(kit, kind: str = "policy_version") -> list[dict]:
    if kit is None:
        return []
    rows = kit.db.query("SELECT body_json FROM records WHERE workspace_id=? AND product='policybook' AND kind=? AND state='current' "
                        "ORDER BY created_at", (CATALOG_WS, kind))
    return [json.loads(r["body_json"]) for r in rows]


def _key(r: dict) -> tuple:
    return (r["merchant_id"], r["version"], tuple(r.get("channel_scope", [])))


def all_records(kit=None) -> list[dict]:
    """Every record (published and pending) with run-time versions overriding the built ones."""
    merged = {}
    for r in demo_records() + load()["records"] + load()["pending"]:
        merged[_key(r)] = r
    for r in runtime_records(kit):
        merged[_key(r)] = r
    return list(merged.values())


def snapshot_lookup(kit=None):
    """digest -> stored snapshot text (or None), for checking exported records that leave the page text out."""
    by = {r["snapshot_digest"]: r["snapshot_text"] for r in all_records(kit) if r.get("snapshot_digest") and r.get("snapshot_text")}
    return by.get


def published(kit=None) -> list[dict]:
    return [r for r in all_records(kit) if r.get("review_status") == "published" and r.get("effective_from")]


def catalog(kit=None) -> PolicyIndex:
    """PolicyIndex of every published record: the shared demo records, the fictional catalog and, when a toolkit
    is given, versions published at run time. Return By imports this."""
    return PolicyIndex(published(kit))


def versions(merchant_id: str, kit=None) -> list[dict]:
    rows = [r for r in all_records(kit) if r["merchant_id"] == merchant_id]
    return sorted(rows, key=lambda r: (r.get("effective_from") or "9999", r["version"], " ".join(r.get("channel_scope", []))))


def targets() -> list[dict]:
    """Store list entries (fictional 150 plus the 3 shared demo merchants)."""
    out = list(load()["targets"])
    seen = {t["merchant_id"] for t in out}
    for r in demo_records():
        if r["merchant_id"] not in seen:
            seen.add(r["merchant_id"])
            out.append({"merchant_id": r["merchant_id"], "name": r["merchant_name"], "category": "demo", "outcome": "extracted",
                        "source_url": r["source_url"], "site_terms": {"use": "fictional_demo"}, "fetch_status": 200,
                        "fetched_at": r["fetched_at"], "aliases": [], "demo": True})
    return out


def target(merchant_id: str) -> dict | None:
    for t in targets():
        if t["merchant_id"] == merchant_id:
            return t
    return None


def find(query: str) -> list[dict]:
    """Merchants matching an id, a name, an alias or a policy link (case-insensitive). Exact id or name wins.
    A link matches by its host: the store's official domain or a subdomain of it, never a look-alike."""
    q = (query or "").strip().lower()
    if not q:
        return []
    ts = targets()
    if "://" in q or q.startswith("www."):
        host = q.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
        hits = []
        for t in ts:
            dom = (t.get("official_domain") or "").lower()
            if not dom and t.get("source_url"):
                dom = t["source_url"].split("://", 1)[-1].split("/", 1)[0].lower()
                dom = dom[4:] if dom.startswith("www.") else dom
            if dom and (host == dom or host.endswith("." + dom)):
                hits.append(t)
        return hits
    exact = [t for t in ts if t["merchant_id"] == q or t["name"].lower() == q
             or any(a["name"].lower() == q for a in t.get("aliases", []))]
    if exact:
        return exact
    return [t for t in ts if q in t["merchant_id"] or q in t["name"].lower() or any(q in a["name"].lower() for a in t.get("aliases", []))]


def warranty(merchant_id: str | None = None) -> list[dict]:
    rows = load()["warranty"]
    return [w for w in rows if merchant_id in (None, "", w["merchant_id"])]


def coverage() -> dict:
    return load().get("coverage", {})


# ------------------------------------------------------------------------------------------------ reviewer role
REVIEWER_KIND = "reviewer_role"


def grant_reviewer(db, handle: str, actor: str = "operator") -> dict:
    """Give an existing account the reviewer role (operator action, audited). Only reviewers may publish, reject or
    withdraw a policy version; the reviewer recorded on a version is the signed-in account, never a typed name."""
    from decisionkit.core import controls
    from decisionkit.core.ids import new_id, now_iso
    h = (handle or "").strip().lower()
    row = db.one("SELECT account_id FROM accounts WHERE handle=?", (h,))
    if row is None:
        raise ValueError(f"no account with handle {h!r}: the person signs in once before the role can be granted")
    body = json.dumps({"account_id": row["account_id"], "handle": h, "granted_by": actor, "granted_at": now_iso()}, sort_keys=True)
    with db.tx() as c:
        got = c.execute("SELECT record_id FROM records WHERE workspace_id=? AND product='policybook' AND kind=? AND dedup_key=?",
                        (CATALOG_WS, REVIEWER_KIND, row["account_id"])).fetchone()
        if got:
            c.execute("UPDATE records SET body_json=?, state='current', updated_at=? WHERE record_id=?", (body, now_iso(), got["record_id"]))
        else:
            c.execute("INSERT INTO records VALUES (?,?,?,?,?,1,'current',?,?,?)",
                      (new_id("rec"), CATALOG_WS, "policybook", REVIEWER_KIND, body, now_iso(), now_iso(), row["account_id"]))
        controls.audit(c, actor, "policybook_reviewer_granted", {"handle": h, "account_id": row["account_id"]})
    return {"handle": h, "account_id": row["account_id"], "role": "reviewer"}


def revoke_reviewer(db, handle: str, actor: str = "operator") -> dict:
    from decisionkit.core import controls
    from decisionkit.core.ids import now_iso
    h = (handle or "").strip().lower()
    row = db.one("SELECT account_id FROM accounts WHERE handle=?", (h,))
    if row is None:
        raise ValueError(f"no account with handle {h!r}")
    with db.tx() as c:
        n = c.execute("UPDATE records SET state='deleted', updated_at=? WHERE workspace_id=? AND product='policybook' AND kind=? AND dedup_key=?",
                      (now_iso(), CATALOG_WS, REVIEWER_KIND, row["account_id"])).rowcount
        controls.audit(c, actor, "policybook_reviewer_revoked", {"handle": h, "account_id": row["account_id"]})
    return {"handle": h, "revoked": bool(n)}


def reviewer_handle(db, account_id: str | None) -> str | None:
    """The handle of a signed-in account that holds the reviewer role, else None."""
    if not account_id:
        return None
    row = db.one("SELECT body_json FROM records WHERE workspace_id=? AND product='policybook' AND kind=? AND dedup_key=? AND state='current'",
                 (CATALOG_WS, REVIEWER_KIND, account_id))
    return json.loads(row["body_json"])["handle"] if row else None
