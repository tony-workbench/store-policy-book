"""python3 -m decisionkit.policybook <command>

  demo                       run the no-key example (lookup, third-party seller note, versions and diff, affected orders,
                             a dead page) and print the results
  lookup MERCHANT [--date D] [--channel online|store] [--seller first_party|third_party] [--region US]
  versions MERCHANT          list every version of a merchant's policy
  diff MERCHANT [--from V] [--to V]
  export [--format json|csv|jsonld] [--merchant M] [--out FILE]
  validate FILE              check a JSON file of policy records; exits 1 on any problem or an empty file
  coverage                   real coverage first (0 of 150 real stores), then the fictional pipeline test
  warranty [MERCHANT]        the separate warranty table
  sandbox [--base-url URL]   print a runnable example request (curl with its Authorization: Bearer token) and its response
  grant-reviewer HANDLE      operator: give a signed-in account the reviewer role (needed to publish, reject, withdraw)
  revoke-reviewer HANDLE     operator: take the reviewer role back
  drill-stale MERCHANT       stale-data-source drill: freeze automatic conclusions, keep history, list affected results
  build                      rebuild data/catalog.json from the local snapshots (deterministic)

Everything runs locally: fictional merchants, local snapshots, a simulated model. No key, no account, no network.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile


def _kit(home=None):
    from decisionkit.core.kit import Toolkit

    from .service import PRODUCT
    kit = Toolkit(home or tempfile.mkdtemp(prefix="policybook-"))
    kit.register(PRODUCT)
    return kit, kit.anonymous()["token"]


def _call(kit, token, method, path, payload, purpose):
    return kit.call(token, method, path, payload, purpose=purpose)


def _brief(r: dict) -> dict:
    d = r.get("data", {})
    return {"result_id": r["result_id"], "status": r["status"], "status_text": d.get("status_text"), "rule_version": r["rule_version"],
            "merchant": d.get("merchant_name"), "record_version": d.get("record_version"), "effective": [d.get("effective_from"), d.get("effective_to")],
            "fields": [{"group": f["label"], "status": f["status_text"], "summary": f["summary"],
                        "quotes": [e["quote"] for e in f["evidence"]]} for f in d.get("fields", [])],
            "missing": r["missing"], "evidence_count": len(r["evidence"]), "checked_at": r["checked_at"]}


def demo() -> dict:
    from decisionkit.core.ids import pin_clock
    pin_clock("2026-12-13T12:00:00Z")
    try:
        kit, tok = _kit()
        out = {"note": "No-key example. Merchants are fictional; the model and the web fetch are simulated locally."}
        r = _call(kit, tok, "GET", "/policies", {"merchant": "harbor-and-pine", "date": "2026-12-05", "channel": "online"}, "look_up_policy")
        out["1_lookup_harbor_and_pine_2026_12_05"] = _brief(r)
        r_old = _call(kit, tok, "GET", "/policies", {"merchant": "harbor-and-pine", "date": "2026-06-01"}, "look_up_policy")
        out["2_same_merchant_older_date_uses_old_version"] = {"record_version": r_old["data"]["record_version"],
                                                              "electronics": r_old["data"]["fields"][1]["summary"]}
        out["3_diff"] = _call(kit, tok, "GET", "/policies/diff", {"merchant": "harbor-and-pine"}, "compare_policy_versions")["changes"]
        aff = _call(kit, tok, "POST", "/policies/affected", {"merchant": "harbor-and-pine", "previous_version": "2026-01-10", "new_version": "2026-11-15",
                                                             "orders": [{"order_id": "ord-1001", "purchase_date": "2026-11-20", "delivery_date": "2026-12-01", "category": "electronics"},
                                                                        {"order_id": "ord-1002", "purchase_date": "2026-11-02", "delivery_date": "2026-11-06", "category": "electronics"}]},
                    "explain_policy_change")
        out["4_affected_orders"] = [{k: o.get(k) for k in ("order_id", "affected", "reason")} for o in aff["data"]["orders"]]
        tp = _call(kit, tok, "GET", "/policies", {"merchant": "loop-market", "date": "2026-12-05", "seller": "third_party"}, "look_up_policy")
        out["5_third_party_listing"] = {"status": tp["status"], "missing": tp["missing"]}
        note = _call(kit, tok, "POST", "/policies/seller-note", {"merchant": "loop-market", "date": "2026-12-05", "order_ref": "LM-55120",
                                                                 "note_text": "Seller return note: You can request a return within 15 days of delivery, starting the day after delivery."},
                     "apply_seller_note")
        out["6_seller_note_applied"] = {"status": note["status"], "order_specific": note["data"]["order_specific"]["value"],
                                        "quotes": [e["quote"] for e in note["evidence"]]}
        dead = [t for t in __import__("decisionkit.policybook.store", fromlist=["targets"]).targets() if t.get("outcome") == "inaccessible"][0]
        r_dead = _call(kit, tok, "GET", "/policies", {"merchant": dead["merchant_id"]}, "look_up_policy")
        out["7_inaccessible_page"] = {"merchant": dead["merchant_id"], "status": r_dead["status"], "status_text": r_dead["data"]["status_text"],
                                      "field_statuses": sorted({f["status"] for f in r_dead["data"]["fields"]})}
        out["8_coverage"] = _call(kit, tok, "GET", "/policies/coverage", {}, "view_policy_coverage")["coverage"]["real_stores"]
        return out
    finally:
        pin_clock(None)


SANDBOX_QUERY = "merchant=cobalt-outfitters&region=US&channel=store&date=2026-12-10"


def sandbox_curl(base_url: str = "http://127.0.0.1:8765") -> str:
    """Two shell lines that run as written against `python3 -m decisionkit serve`: get an anonymous session token, then send
    it as the Authorization: Bearer header with the purpose header. The same lines are shown on the Policy Book page."""
    b = base_url.rstrip("/")
    return (f"TOKEN=$(curl -s -X POST {b}/api/session/anonymous | python3 -c \"import json,sys; print(json.load(sys.stdin)['token'])\")\n"
            f"curl -s -H \"Authorization: Bearer $TOKEN\" -H \"X-Purpose: look_up_policy\" \"{b}/api/policies?{SANDBOX_QUERY}\"")


def sandbox(base_url: str = "http://127.0.0.1:8765") -> dict:
    kit, tok = _kit()
    req = {"merchant": "cobalt-outfitters", "region": "US", "channel": "store", "date": "2026-12-10"}
    res = _call(kit, tok, "GET", "/policies", req, "look_up_policy")
    return {"http": f"GET /api/policies?{SANDBOX_QUERY}  (headers Authorization: Bearer <token from POST /api/session/anonymous>, "
                    "X-Purpose: look_up_policy)",
            "curl": sandbox_curl(base_url),
            "curl_note": "Start the server first: python3 -m decisionkit serve --port 8765. The token is an anonymous session; no account is needed.",
            "sdk": "from decisionkit.sdk import Client; Client().policies(merchant='cobalt-outfitters', region='US', channel='store', date='2026-12-10')",
            "request": req, "response": _brief(res)}


def grant(handle: str, revoke: bool = False) -> dict:
    """Operator command: give (or take back) the reviewer role for an account in the toolkit at DK_HOME."""
    from decisionkit.core.kit import Toolkit

    from . import store
    kit = Toolkit()
    try:
        return store.revoke_reviewer(kit.db, handle) if revoke else store.grant_reviewer(kit.db, handle)
    finally:
        kit.db.close()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python3 -m decisionkit.policybook", description="Store Policy Book: versioned US store return and price-adjustment policies (fictional demo data)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("demo")
    lk = sub.add_parser("lookup")
    lk.add_argument("merchant")
    lk.add_argument("--date", default=None)
    lk.add_argument("--channel", default="online")
    lk.add_argument("--seller", default="first_party")
    lk.add_argument("--region", default="US")
    v = sub.add_parser("versions")
    v.add_argument("merchant")
    d = sub.add_parser("diff")
    d.add_argument("merchant")
    d.add_argument("--from", dest="frm", default=None)
    d.add_argument("--to", default=None)
    e = sub.add_parser("export")
    e.add_argument("--format", default="json", choices=["json", "csv", "jsonld"])
    e.add_argument("--merchant", default=None)
    e.add_argument("--out", default=None)
    va = sub.add_parser("validate")
    va.add_argument("file")
    sub.add_parser("coverage")
    w = sub.add_parser("warranty")
    w.add_argument("merchant", nargs="?", default=None)
    sbx = sub.add_parser("sandbox")
    sbx.add_argument("--base-url", default="http://127.0.0.1:8765")
    gr = sub.add_parser("grant-reviewer")
    gr.add_argument("handle")
    rr = sub.add_parser("revoke-reviewer")
    rr.add_argument("handle")
    ds = sub.add_parser("drill-stale")
    ds.add_argument("merchant")
    sub.add_parser("build")
    a = p.parse_args(argv)
    if a.cmd == "build":
        from .build import main as bmain
        return bmain()
    if a.cmd == "demo":
        print(json.dumps(demo(), indent=1, default=str))
        return 0
    if a.cmd == "sandbox":
        print(json.dumps(sandbox(a.base_url), indent=1, default=str))
        return 0
    if a.cmd in ("grant-reviewer", "revoke-reviewer"):
        try:
            print(json.dumps(grant(a.handle, revoke=a.cmd == "revoke-reviewer"), indent=1))
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        return 0
    if a.cmd == "validate":
        from .engine import validate_records
        from .store import snapshot_lookup
        try:
            data = json.loads(open(a.file, encoding="utf-8").read())
        except (OSError, json.JSONDecodeError) as exc:
            print(json.dumps({"valid": False, "problem": f"cannot read {a.file}: {exc}"}))
            return 1
        out = validate_records(data, snapshot_lookup())
        if out["empty"]:
            out["valid"] = False
            out["problem"] = "no records to check: an empty file never passes"
        print(json.dumps(out, indent=1))
        return 0 if out["valid"] else 1
    kit, tok = _kit()
    if a.cmd == "lookup":
        r = _call(kit, tok, "GET", "/policies", {"merchant": a.merchant, "date": a.date, "channel": a.channel, "seller": a.seller, "region": a.region},
                  "look_up_policy")
        print(json.dumps(r, indent=1, default=str))
    elif a.cmd == "versions":
        print(json.dumps(_call(kit, tok, "GET", "/policies/versions", {"merchant": a.merchant}, "list_policy_versions"), indent=1))
    elif a.cmd == "diff":
        q = {"merchant": a.merchant}
        if a.frm:
            q["from"] = a.frm
        if a.to:
            q["to"] = a.to
        print(json.dumps(_call(kit, tok, "GET", "/policies/diff", q, "compare_policy_versions"), indent=1))
    elif a.cmd == "export":
        q = {"format": a.format}
        if a.merchant:
            q["merchant"] = a.merchant
        out = _call(kit, tok, "GET", "/policies/export", q, "export_policies")
        if a.out:
            open(a.out, "w", encoding="utf-8").write(out["content"])
            print(json.dumps({"wrote": a.out, "count": out["count"], "format": out["format"]}))
        else:
            sys.stdout.write(out["content"] + ("\n" if not out["content"].endswith("\n") else ""))
    elif a.cmd == "coverage":
        print(json.dumps(_call(kit, tok, "GET", "/policies/coverage", {}, "view_policy_coverage"), indent=1))
    elif a.cmd == "warranty":
        q = {"merchant": a.merchant} if a.merchant else {}
        print(json.dumps(_call(kit, tok, "GET", "/policies/warranty", q, "view_warranty"), indent=1))
    elif a.cmd == "drill-stale":
        from decisionkit.core.ids import pin_clock

        from .service import stale_drill
        first = _call(kit, tok, "GET", "/policies", {"merchant": a.merchant, "date": "2026-12-05"}, "look_up_policy")
        pin_clock("2027-06-01T00:00:00Z")
        try:
            drill = stale_drill(kit, __import__("decisionkit.policybook.store", fromlist=["find"]).find(a.merchant)[0]["merchant_id"])
            second = _call(kit, tok, "GET", "/policies", {"merchant": a.merchant, "date": "2026-12-05"}, "look_up_policy")
        finally:
            pin_clock(None)
        print(json.dumps({"before": {"result_id": first["result_id"], "status": first["status"]}, "drill": drill,
                          "after": {"status": second["status"], "automatic_conclusions": second["data"].get("automatic_conclusions"),
                                    "fields_kept": len(second["data"].get("fields", [])), "evidence_kept": len(second["evidence"])},
                          "note": "Clock pinned to 2027-06-01 to make the snapshot older than its 30-day maximum age."}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
