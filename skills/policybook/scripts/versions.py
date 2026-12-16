"""List a store's policy versions, or compare two of them field by field.

python3 skills/policybook/scripts/versions.py harbor-and-pine [--diff] [--from 2026-01-10 --to 2026-11-15]
"""
from __future__ import annotations

import argparse
import sys

from _client import call, client, run


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("merchant")
    p.add_argument("--diff", action="store_true")
    p.add_argument("--from", dest="frm")
    p.add_argument("--to")
    a = p.parse_args()

    def go():
        c = client()
        if not a.diff:
            return call(c, "GET", "/policies/versions", {"merchant": a.merchant}, "list_policy_versions")
        q = {"merchant": a.merchant}
        if a.frm:
            q["from"] = a.frm
        if a.to:
            q["to"] = a.to
        d = call(c, "GET", "/policies/diff", q, "compare_policy_versions")
        return {"merchant_id": d["merchant_id"], "from_version": d["from_version"], "to_version": d["to_version"],
                "changed_fields": d["changed_fields"],
                "changes": [{"field": x["field"], "label": x["label"], "before": x["before_summary"], "after": x["after_summary"]} for x in d["changes"]]}
    return run(go)


if __name__ == "__main__":
    sys.exit(main())
