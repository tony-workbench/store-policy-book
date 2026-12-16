"""Export published policy records as JSON, CSV or schema.org JSON-LD, or show coverage and gaps.

python3 skills/policybook/scripts/export.py --format csv [--merchant harbor-and-pine] [--out file]
python3 skills/policybook/scripts/export.py --coverage
"""
from __future__ import annotations

import argparse
import sys

from _client import call, client, run


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--format", default="json", choices=["json", "csv", "jsonld"])
    p.add_argument("--merchant")
    p.add_argument("--out")
    p.add_argument("--coverage", action="store_true")
    a = p.parse_args()

    def go():
        c = client()
        if a.coverage:
            cov = call(c, "GET", "/policies/coverage", {}, "view_policy_coverage")
            return {"real_stores": cov["coverage"]["real_stores"], "fictional_pipeline": {k: v for k, v in cov["coverage"]["fictional_pipeline"].items() if k != "gaps"},
                    "gap_count": len(cov["coverage"]["fictional_pipeline"]["gaps"]), "evaluation": cov["evaluation"]}
        q = {"format": a.format}
        if a.merchant:
            q["merchant"] = a.merchant
        out = call(c, "GET", "/policies/export", q, "export_policies")
        if a.out:
            with open(a.out, "w", encoding="utf-8") as fh:
                fh.write(out["content"])
            return {"written": a.out, "format": out["format"], "count": out["count"]}
        return {"format": out["format"], "count": out["count"], "content": out["content"] if len(out["content"]) < 20000 else out["content"][:20000] + "..."}
    return run(go)


if __name__ == "__main__":
    sys.exit(main())
