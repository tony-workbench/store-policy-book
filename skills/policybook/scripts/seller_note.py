"""Apply a marketplace seller's order-specific return note next to the platform's general rule.

python3 skills/policybook/scripts/seller_note.py loop-market "Seller return note: ..." [--date 2026-12-05] [--order-ref LM-1]
"""
from __future__ import annotations

import argparse
import sys

from _client import call, client, run


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("merchant")
    p.add_argument("note_text")
    p.add_argument("--date")
    p.add_argument("--order-ref", default="")
    a = p.parse_args()
    q = {"merchant": a.merchant, "note_text": a.note_text, "order_ref": a.order_ref}
    if a.date:
        q["date"] = a.date

    def go():
        r = call(client(), "POST", "/policies/seller-note", q, "apply_seller_note")
        d = r["data"]
        return {"status": r["status"], "order_specific": d["order_specific"], "general_rule": {k: d["general_rule"][k] for k in ("status", "summary")},
                "missing": r["missing"], "envelope": {k: r[k] for k in ("result_id", "rule_version", "checked_at")}}
    return run(go)


if __name__ == "__main__":
    sys.exit(main())
