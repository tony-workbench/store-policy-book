"""Look up a store's return and price-adjustment policy for a date, channel and seller.

python3 skills/policybook/scripts/lookup.py harbor-and-pine --date 2026-12-05 --channel online [--seller third_party]
"""
from __future__ import annotations

import argparse
import sys

from _client import call, client, lookup_view, run


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("merchant")
    p.add_argument("--date")
    p.add_argument("--channel", default="online", choices=["online", "store"])
    p.add_argument("--seller", default="first_party", choices=["first_party", "third_party"])
    p.add_argument("--region", default="US")
    a = p.parse_args()
    q = {"merchant": a.merchant, "channel": a.channel, "seller": a.seller, "region": a.region}
    if a.date:
        q["date"] = a.date
    return run(lambda: lookup_view(call(client(), "GET", "/policies", q, "look_up_policy")))


if __name__ == "__main__":
    sys.exit(main())
