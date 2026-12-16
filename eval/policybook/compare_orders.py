"""Developer comparison (plan p.11, P11.3): last-return-day answers from the Policy Book vs a flat
"30 days from purchase" rule that a developer might hard-code, on fictional redacted orders.

Real customer orders were not available in this build, so the orders are generated (fictional, no names, no addresses,
order ids only). The correct answer for each order is computed from the scenario truth (the generator's field values),
not from the Policy Book. Developer review time was not measured: no developer took part.

Called by eval/policybook/run.py; can also be run alone: python3 eval/policybook/compare_orders.py
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from decisionkit.policybook import engine  # noqa: E402
from decisionkit.policybook.pipeline import RULE_VERSION  # noqa: E402

SEED = 1103
N_ORDERS = 300


def _orders(truth, data):
    rng = random.Random(SEED)
    published = {}
    for r in data["records"]:
        if any(s.endswith(":third_party") for s in r["channel_scope"]):
            continue
        published.setdefault(r["merchant_id"], []).append(r)
    mids = sorted(published)
    tmap = {m["merchant_id"]: m for m in truth["merchants"]}
    orders = []
    for i in range(N_ORDERS):
        mid = rng.choice(mids)
        m = tmap[mid]
        cats = [e["category"] for e in (m["fields"]["category_exceptions"].get("value") or []) if e.get("category")]
        purchase = f"2026-{rng.randint(9, 12):02d}-{rng.randint(1, 28):02d}"
        delivery_lag = rng.randint(1, 6)
        from datetime import date, timedelta
        delivery = (date.fromisoformat(purchase) + timedelta(days=delivery_lag)).isoformat()
        o = {"order_id": f"ord-{i + 1:04d}", "merchant_id": mid, "purchase_date": purchase, "delivery_date": delivery,
             "category": rng.choice(cats) if cats and rng.random() < 0.4 else "general", "redacted": True}
        tiers = [t["tier"] for t in (m["fields"]["membership_extension"].get("value") or [])]
        if tiers and rng.random() < 0.3:
            o["member_tier"] = rng.choice(tiers)
        orders.append(o)
    return orders, published


def _in_force(recs, on):
    best = None
    for r in recs:
        if r.get("effective_from") and r["effective_from"] <= on and (best is None or r["effective_from"] > best["effective_from"]):
            best = r
    return best


def _truth_fields(truth, mid, on):
    m = next(x for x in truth["merchants"] if x["merchant_id"] == mid)
    fields = m["fields"]
    for c in truth["changes"]:
        if c["merchant_id"] == mid and c["kind"] == "field_change" and c["new_effective_from"] <= on:
            fields = c["fields_after"]
    if m["effective"].get("date") and m["effective"]["date"] > on:
        return None
    return {"fields": fields}


def run(truth, data) -> dict:
    orders, published = _orders(truth, data)
    pb_exact = base_exact = pb_confirm = truth_known = 0
    pb_wrong_confirmed = 0
    failures = []
    rows = []
    for o in orders:
        tf = _truth_fields(truth, o["merchant_id"], o["purchase_date"])
        rec = _in_force(published[o["merchant_id"]], o["purchase_date"])
        want = engine.window_end(tf, o) if tf else {"date": None, "certainty": "to_confirm"}
        got = engine.window_end(rec, o) if rec else {"date": None, "certainty": "to_confirm", "reasons": ["no version in force"]}
        from datetime import date, timedelta
        base = (date.fromisoformat(o["purchase_date"]) + timedelta(days=30)).isoformat()
        known = want.get("date") is not None
        truth_known += known
        if got.get("date") is None:
            pb_confirm += 1
        if known and got.get("date") == want["date"]:
            pb_exact += 1
        elif known and got.get("date") is not None:
            pb_wrong_confirmed += 1
            failures.append({"id": o["order_id"], "stage": "rule", "detail": f"policybook {got.get('date')} vs truth {want['date']}"})
        if known and base == want["date"]:
            base_exact += 1
        rows.append({"order_id": o["order_id"], "merchant_id": o["merchant_id"], "truth": want.get("date"), "policybook": got.get("date"),
                     "policybook_certainty": got.get("certainty"), "baseline": base})
    measured = {"orders": len(orders), "truth_has_date": truth_known, "policybook_exact": pb_exact, "baseline_exact": base_exact,
                "policybook_left_to_confirm": pb_confirm, "policybook_wrong_date": pb_wrong_confirmed,
                "developer_review_time": "not measured: no developer took part in this build"}
    return {
        "product": "policybook", "batch": "compare-orders", "generated_by": "eval/policybook/run.py", "rule_version": RULE_VERSION,
        "dataset_version": truth["dataset_version"], "sample_source": f"synthetic fictional redacted orders, seed {SEED}; real customer orders unavailable",
        "simulated_model": True, "denominator": len(orders), "undecidable": len(orders) - truth_known,
        "per_class": {"truth_has_date": {"n": truth_known, "correct": pb_exact, "rate": round(pb_exact / truth_known, 4) if truth_known else None},
                      "baseline_flat_30_days": {"n": truth_known, "correct": base_exact, "rate": round(base_exact / truth_known, 4) if truth_known else None}},
        "targets": {"comparison_reported": "comparison script on fictional redacted orders; real customer orders and review time reported honestly"},
        "measured": measured, "met": {"comparison_reported": True},
        "rows_sample": rows[:20], "failures": failures,
        "notes": ("Uses the simplified last-day calculation in decisionkit/policybook/engine.py for both the truth and the Policy Book "
                  "answer; Return By owns the full rules. Orders whose truth policy has no stated window are undecidable here. "
                  "Real customer orders were unavailable and developer review time was not measured."),
    }


if __name__ == "__main__":
    from decisionkit.policybook import build
    t = json.loads((Path(__file__).resolve().parent / "data" / "truth.json").read_text())
    print(json.dumps(run(t, build.run())["measured"], indent=1))
