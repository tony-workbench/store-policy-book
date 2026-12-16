"""Validate a policy record file before using it. Refuses values without evidence, values that do not match their quotes,
an effective date that does not match its quoted date, fetch dates used as effective dates, warranty merged into return
fields, and empty files. Records exported without page text are checked against the stored snapshot with the same digest.

python3 skills/policybook/scripts/validate.py records.json      (exit 1 when refused)
"""
from __future__ import annotations

import argparse
import json
import sys

from _client import call, client, emit


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file")
    a = p.parse_args()
    with open(a.file, encoding="utf-8") as fh:
        body = json.load(fh)
    if isinstance(body, list):
        body = {"records": body}
    out = call(client(), "POST", "/policies/validate", body, "validate_policy_records")
    emit(out)
    return 0 if out.get("valid") else 1


if __name__ == "__main__":
    sys.exit(main())
