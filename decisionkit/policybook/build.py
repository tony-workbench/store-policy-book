"""Build the fictional catalog: run every store through the pipeline, publish what passes review, apply the
made-up page changes as new versions, and write data/catalog.json with the coverage and gaps report.

Run: python3 -m decisionkit.policybook build   (deterministic: same inputs give the same file)

The review step here is simulated: a record is published only when every rule check passes and the page states
an effective date. The reviewer is labeled "sim-reviewer"; a human reviewer is required before real use.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from decisionkit.core.policy_schema import FIELD_GROUPS
from decisionkit.core.simmodel import SimModel

from . import pipeline
from .pipeline import DATA, DEDUP_RULE, RULE_VERSION, SIM_REVIEWER

DATASET_VERSION = "policybook-fictional-150-v1"
REAL_COVERAGE_STATEMENT = ("Real-store coverage: 0 of 150. No real store page could be fetched in this build (no network access), "
                           "so no real store policy is published. The 150 stores in this catalog are fictional and only test the pipeline.")


def run(model_mode: str = "ok", seed: int = 7) -> dict:
    rows = pipeline.load_candidates()
    targets, merged = pipeline.dedupe(rows)
    fetcher = pipeline.Fetcher()
    model = SimModel(model_mode, seed=seed)
    entries, records, pending, warranty, review_log = [], [], [], [], []
    for t in targets:
        out = pipeline.process(t, fetcher, model)
        entry = {k: out.get(k) for k in ("merchant_id", "merchant_name", "category", "outcome", "reason", "source_url", "rejected_urls",
                                         "site_terms", "fetch_status", "fetched_at", "aliases", "legal_entity", "official_domain")}
        entry["name"] = entry.pop("merchant_name")
        entry["versions"] = []
        if out["record"] is not None:
            for rec in [out["record"]] + ([out["third_party_record"]] if out["third_party_record"] else []):
                try:
                    pub = pipeline.publish(rec, SIM_REVIEWER, decided_at=rec["fetched_at"])["record"]
                    records.append(pub)
                    entry["versions"].append(pub["version"])
                    review_log.append({"merchant_id": rec["merchant_id"], "version": rec["version"], "scope": rec["channel_scope"],
                                       "decision": "published", "reviewer": SIM_REVIEWER, "at": rec["fetched_at"]})
                except ValueError as exc:
                    rec = dict(rec)
                    rec["review_notes"] = rec.get("review_notes", []) + [f"not published: {exc}"]
                    pending.append(rec)
                    review_log.append({"merchant_id": rec["merchant_id"], "version": rec["version"], "scope": rec["channel_scope"],
                                       "decision": "held_pending_review", "reason": str(exc), "at": rec["fetched_at"]})
            entry["record_state"] = "published" if entry["versions"] else "pending_review"
            warranty.append(out["warranty"])
        else:
            entry["record_state"] = "inaccessible"
            warranty.append(inaccessible_warranty(out))
        entries.append(entry)
    changes = apply_changes(targets, records, model, review_log, warranty)
    data = {"notice": "Fictional merchants generated for testing. Not real store policies.", "dataset_version": DATASET_VERSION,
            "rule_version": RULE_VERSION, "built_by": "python3 -m decisionkit.policybook build", "model_mode": model_mode,
            "dedup_rule": DEDUP_RULE, "targets": entries, "merged": merged, "records": records, "pending": pending,
            "warranty": warranty, "review_log": review_log, "changes": changes}
    data["coverage"] = coverage(data, len(rows))
    return data


def inaccessible_warranty(out: dict) -> dict:
    """A store whose page could not be read still gets a warranty row, marked inaccessible with the reason (P5.11)."""
    return {"merchant_id": out["merchant_id"], "version": None, "status": "inaccessible", "value": None,
            "source_url": out.get("source_url"), "fetched_at": out.get("fetched_at"), "evidence": [],
            "review_reasons": [f"the page could not be read: {out.get('reason')}"], "effective_to": None}


def reversion_warranty(warranty: list, new: dict | None, new_version: str | None, fetched_at: str) -> str:
    """Re-version the warranty row when a page changes (P5.11). A new row is added when the warranty terms changed or the
    page got a new published version; the previous row is closed (effective_to). Returns what was done."""
    if not warranty or new is None:
        return "no_warranty_row"
    current = [w for w in warranty if w["merchant_id"] == new["merchant_id"] and not w.get("effective_to")]
    prev = current[-1] if current else None
    changed = prev is None or (prev.get("status"), prev.get("value")) != (new.get("status"), new.get("value"))
    if not changed and not new_version:
        return "rechecked_no_change"
    row = dict(new, effective_to=None)
    if new_version:
        row["version"] = new_version
    if prev is not None:
        prev["effective_to"] = row["version"] or fetched_at
        row["previous_version"] = prev.get("version")
    warranty.append(row)
    return "new_version" + ("" if changed else " (terms unchanged; follows the new page version)")


def apply_changes(targets, records, model, review_log, warranty=None) -> list[dict]:
    """Ingest each changed page; publish a new version only when a field changed. The warranty row follows the page."""
    spec = json.loads((DATA / "changes.json").read_text())["changes"]
    by_id = {t["merchant_id"]: t for t in targets}
    out = []
    for c in spec:
        row = by_id[c["merchant_id"]]
        text = (DATA / c["snapshot"]).read_text(encoding="utf-8")
        fetcher = pipeline.Fetcher({c["url"]: {"status": c["fetch_status"], "fetched_at": c["fetched_at"], "text": text}})
        res = pipeline.process(row, fetcher, model)
        news = [res["record"]] + ([res["third_party_record"]] if res["third_party_record"] else [])
        entry = None
        for new in news:
            current = [r for r in records if r["merchant_id"] == row["merchant_id"] and r["channel_scope"] == new["channel_scope"]
                       and not r.get("effective_to")]
            prev = current[0] if current else None
            diff = pipeline.field_diff(prev, new)
            part = {"change_id": c["change_id"], "merchant_id": row["merchant_id"], "scope": new["channel_scope"],
                    "from_version": diff["from_version"], "new_snapshot_digest": new["snapshot_digest"], "fetched_at": c["fetched_at"],
                    "changed_fields": diff["changed_fields"], "wording_only_fields": [w["field"] for w in diff["wording_only"]],
                    "snapshot_changed": diff["snapshot_changed"]}
            if diff["changed_fields"]:
                try:
                    pub = pipeline.publish(new, SIM_REVIEWER, previous=prev, decided_at=c["fetched_at"])
                    if prev is not None:
                        records[records.index(prev)] = pub["previous"]
                    records.append(pub["record"])
                    part.update(decision="published", to_version=pub["record"]["version"])
                    review_log.append({"merchant_id": row["merchant_id"], "version": pub["record"]["version"], "scope": new["channel_scope"],
                                       "decision": "published", "reviewer": SIM_REVIEWER, "at": c["fetched_at"],
                                       "changed_fields": diff["changed_fields"]})
                except ValueError as exc:
                    part.update(decision="held_pending_review", reason=str(exc))
            else:
                part.update(decision="no_new_version", reason="page text changed but no field changed; the snapshot is recorded as re-checked")
                review_log.append({"merchant_id": row["merchant_id"], "version": diff["from_version"], "scope": new["channel_scope"],
                                   "decision": "rechecked_no_field_change", "at": c["fetched_at"]})
            if entry is None:
                entry = part
            else:
                entry.setdefault("other_scopes", []).append(part)
        if warranty is not None:
            entry["warranty"] = reversion_warranty(warranty, res.get("warranty"), entry.get("to_version"), c["fetched_at"])
        out.append(entry)
    return out


def coverage(data: dict, candidate_rows: int) -> dict:
    slots = Counter()
    by_group = {g: Counter() for g in FIELD_GROUPS}
    gaps = []
    main = {}
    for r in data["records"] + data["pending"]:
        if any(s.endswith(":third_party") for s in r["channel_scope"]):
            continue
        cur = main.get(r["merchant_id"])
        if cur is None or (r.get("effective_from") or "") > (cur.get("effective_from") or ""):
            main[r["merchant_id"]] = r
    for t in data["targets"]:
        r = main.get(t["merchant_id"])
        if r is None:
            for g in FIELD_GROUPS:
                slots["inaccessible"] += 1
                by_group[g]["inaccessible"] += 1
            gaps.append({"merchant_id": t["merchant_id"], "gap": "inaccessible", "reason": t["reason"]})
            continue
        if r["review_status"] != "published":
            gaps.append({"merchant_id": t["merchant_id"], "gap": "record pending review", "reason": "; ".join(r.get("review_notes", []))})
        for g in FIELD_GROUPS:
            st = r["fields"][g]["status"]
            slots[st] += 1
            by_group[g][st] += 1
            if st in ("conflicting", "pending_review"):
                gaps.append({"merchant_id": t["merchant_id"], "gap": f"{g} {st}", "reason": "; ".join(r["fields"][g].get("review_reasons", []))
                             or r["fields"][g].get("note", "")})
    by_category = {}
    for t in data["targets"]:
        c = by_category.setdefault(t.get("category") or "unknown", Counter())
        c["stores"] += 1
        c[t["record_state"]] += 1
    outcomes = Counter(t["outcome"] if t["outcome"] != "inaccessible" else "inaccessible: " + t["reason"] for t in data["targets"])
    states = Counter(t["record_state"] for t in data["targets"])
    return {
        "real_stores": {"target": 150, "covered": 0, "statement": REAL_COVERAGE_STATEMENT},
        "fictional_pipeline": {
            "label": "Pipeline test on fictional pages; not a measure of real-store coverage.",
            "candidate_rows": candidate_rows, "duplicates_merged": len(data["merged"]), "targets": len(data["targets"]),
            "source_checked": sum(1 for t in data["targets"] if t.get("outcome")),
            "page_outcomes": dict(sorted(outcomes.items())), "record_states": dict(sorted(states.items())),
            "field_slots": len(data["targets"]) * len(FIELD_GROUPS), "slots_by_status": dict(sorted(slots.items())),
            "by_group": {g: dict(sorted(c.items())) for g, c in by_group.items()},
            "by_category": {k: dict(sorted(v.items())) for k, v in sorted(by_category.items())},
            "source_limits": "Local snapshot pages of fictional US stores (one return policy page per store, plus the site terms page); "
                             "no live fetch; region US only; reviewer is the automated rule-check reviewer.",
            "published_versions": len(data["records"]), "version_changes_published": sum(1 for c in data["changes"] if c.get("decision") == "published"),
            "gaps": gaps,
        },
        "demo_merchants": 3,
        "warranty_table_rows": len(data["warranty"]),
        "note": "Warranty is a separate table and is not counted in the 1,200 return and price-adjustment field slots.",
    }


def main(out: Path | None = None) -> int:
    data = run()
    path = out or (DATA / "catalog.json")
    path.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n")
    cov = data["coverage"]["fictional_pipeline"]
    print(f"wrote {path}: {len(data['records'])} published versions, {len(data['pending'])} pending, "
          f"{cov['record_states']}, slots {cov['slots_by_status']}")
    return 0
