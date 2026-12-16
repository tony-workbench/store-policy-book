"""Explain, order by order, whether a policy change affects past orders.

python3 skills/policybook/scripts/affected.py harbor-and-pine 2026-01-10 2026-11-15 orders.json
orders.json: [{"order_id": "...", "purchase_date": "YYYY-MM-DD", "delivery_date": "YYYY-MM-DD", "category": "electronics"}]
"""
from __future__ import annotations

import argparse
import json
import sys

from _client import call, client, run


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("merchant")
    p.add_argument("previous_version")
    p.add_argument("new_version")
    p.add_argument("orders_file")
    a = p.parse_args()

    def go():
        with open(a.orders_file, encoding="utf-8") as fh:
            orders = json.load(fh)
        r = call(client(), "POST", "/policies/affected", {"merchant": a.merchant, "previous_version": a.previous_version,
                                                          "new_version": a.new_version, "orders": orders}, "explain_policy_change")
        return {"status": r["status"], "summary": r["data"]["summary"], "orders": r["data"]["orders"],
                "quotes": [e["quote"] for e in r["evidence"]], "envelope": {k: r[k] for k in ("result_id", "rule_version", "checked_at", "missing")}}
    return run(go)


if __name__ == "__main__":
    sys.exit(main())
