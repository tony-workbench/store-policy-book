"""Store Policy Book through the gateway: lookup envelope, versions, diff, exports, review and publish events,
subscriptions, change explanations, seller notes, stale-source drill, corrections, CLI."""
from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import decisionkit.policybook.service as svc
from decisionkit.core import controls
from decisionkit.core.envelope import check_envelope
from decisionkit.core.ids import pin_clock
from decisionkit.core.kit import NeedsSignIn, Toolkit
from decisionkit.policybook import store

ROOT = Path(__file__).resolve().parents[1]
SNAP = ROOT / "decisionkit" / "policybook" / "data" / "snapshots"
MID = "upland-mill-department-store"


class Base(unittest.TestCase):
    clock = "2026-12-13T12:00:00Z"

    def setUp(self):
        pin_clock(self.clock)
        self.tmp = tempfile.mkdtemp()
        self.kit = Toolkit(self.tmp)
        self.kit.register(svc.PRODUCT)
        self.anon = self.kit.anonymous()["token"]

    def tearDown(self):
        pin_clock(None)
        self.kit.db.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def get(self, path, payload, purpose, token=None):
        return self.kit.call(token or self.anon, "GET", path, payload, purpose=purpose)

    def post(self, path, payload, purpose, token=None):
        return self.kit.call(token or self.anon, "POST", path, payload, purpose=purpose)

    def lookup(self, **q):
        return self.get("/policies", q, "look_up_policy")

    def signed(self, handle="reviewer", reviewer_role=True):
        tok = self.kit.sign_in(self.kit.anonymous()["token"], handle)["token"]
        if reviewer_role:
            store.grant_reviewer(self.kit.db, handle)
        return tok


class LookUp(Base):
    def test_envelope_quotes_and_eight_groups(self):
        r = self.lookup(merchant="harbor-and-pine", date="2026-12-05", channel="online")
        self.assertEqual(check_envelope(r), [])
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["data"]["record_version"], "2026-11-15")
        self.assertEqual(len(r["data"]["fields"]), 8)
        for f in r["data"]["fields"]:
            self.assertTrue(f["status_text"], "every status has text, never color alone")
        self.assertTrue(r["evidence"])
        for e in r["evidence"]:
            self.assertTrue(e["quote"])
        self.assertEqual(r["sources"][0][0], "policybook:harbor-and-pine")

    def test_old_date_uses_old_version(self):
        r = self.lookup(merchant="harbor-and-pine", date="2026-06-01")
        self.assertEqual(r["data"]["record_version"], "2026-01-10")

    def test_fictional_record_lookup_and_fields(self):
        r = self.lookup(merchant=MID, date="2026-12-10", channel="store")
        self.assertIn(r["status"], ("ok", "to_confirm"))
        rw = r["data"]["fields"][0]
        self.assertEqual(rw["group"], "return_window")
        self.assertIn("14", rw["summary"])
        self.assertEqual(r["data"]["effective_from"], "2026-10-06")
        self.assertTrue(r["data"]["reviewer"])

    def test_dead_page_is_incomplete_and_every_field_inaccessible(self):
        dead = [t for t in store.targets() if t.get("outcome") == "inaccessible"]
        for t in dead:
            r = self.lookup(merchant=t["merchant_id"])
            self.assertEqual(r["status"], "incomplete")
            self.assertEqual({f["status"] for f in r["data"]["fields"]}, {"inaccessible"})
            self.assertTrue(r["missing"])

    def test_pending_effective_date_is_to_confirm_draft(self):
        held = [t for t in store.targets() if t.get("record_state") == "pending_review"]
        self.assertTrue(held)
        r = self.lookup(merchant=held[0]["merchant_id"])
        self.assertEqual(r["status"], "to_confirm")
        self.assertTrue(any(m["field"] == "effective_from" for m in r["missing"]))

    def test_ambiguous_or_unknown_merchant_asks(self):
        r = self.lookup(merchant="zzz-not-a-store")
        self.assertEqual(r["status"], "needs_input")

    def test_third_party_listing_needs_seller_terms(self):
        r = self.lookup(merchant="loop-market", date="2026-12-05", seller="third_party")
        self.assertEqual(r["status"], "to_confirm")
        self.assertTrue(any("start_event" in m["field"] for m in r["missing"]))

    def test_bad_inputs_are_refused(self):
        with self.assertRaises(Exception):
            self.lookup(merchant=MID, channel="phone")
        with self.assertRaises(Exception):
            self.lookup(merchant=MID, date="13/12/2026")

    def test_correction_makes_a_new_result(self):
        r = self.lookup(merchant="harbor-and-pine", date="2026-12-05")
        out = self.kit.correct(self.anon, r["result_id"], {"date": "2026-06-01"})
        self.assertEqual(out["result"]["data"]["record_version"], "2026-01-10")
        self.assertTrue(self.kit.result(self.anon, r["result_id"])["stale"])


class VersionsAndExports(Base):
    def test_versions_and_diff(self):
        v = self.get("/policies/versions", {"merchant": "harbor-and-pine"}, "list_policy_versions")
        self.assertGreaterEqual(len(v["versions"]), 2)
        d = self.get("/policies/diff", {"merchant": "harbor-and-pine"}, "compare_policy_versions")
        self.assertTrue(d["changed_fields"])
        for c in d["changes"]:
            self.assertIn("before_summary", c)

    def test_exports_json_csv_jsonld(self):
        j = json.loads(self.get("/policies/export", {"format": "json", "merchant": MID}, "export_policies")["content"])
        self.assertTrue(j["records"])
        c = self.get("/policies/export", {"format": "csv"}, "export_policies")
        rows = list(csv.DictReader(io.StringIO(c["content"])))
        self.assertGreater(len(rows), 100)
        self.assertIn("status", rows[0])
        ld = json.loads(self.get("/policies/export", {"format": "jsonld", "merchant": "harbor-and-pine"}, "export_policies")["content"])
        self.assertEqual(ld[0]["@type"], "MerchantReturnPolicy")
        s = self.get("/policies/schemaorg", {"merchant": MID}, "export_schema_org")
        self.assertTrue(s["documents"])

    def test_coverage_shows_zero_real_stores_first(self):
        c = self.get("/policies/coverage", {}, "view_policy_coverage")
        self.assertEqual(c["coverage"]["real_stores"]["covered"], 0)
        self.assertIn("evaluation", c)

    def test_warranty_table_is_separate(self):
        w = self.get("/policies/warranty", {"merchant": MID}, "view_warranty")
        self.assertEqual(w["table"], "warranty")
        self.assertTrue(w["rows"])

    def test_search(self):
        s = self.get("/policies/search", {"q": "upland mill"}, "search_merchants")
        self.assertIn(MID, [m["merchant_id"] for m in s["merchants"]])

    def test_validate_endpoint(self):
        good = store.versions(MID)[0]
        self.assertTrue(self.post("/policies/validate", {"record": good}, "validate_policy_records")["valid"])
        bad = json.loads(json.dumps(good))
        bad["fields"]["return_window"]["evidence"] = []
        self.assertFalse(self.post("/policies/validate", {"record": bad}, "validate_policy_records")["valid"])
        self.assertFalse(self.post("/policies/validate", {"records": []}, "validate_policy_records")["valid"])


class ReviewAndPublish(Base):
    def new_page(self):
        text = (SNAP / f"{MID}.txt").read_text()
        return (text.replace("Effective October 6, 2026.", "Effective December 20, 2026.")
                    .replace("Most items can be returned within 14 days of purchase.", "Most items can be returned within 21 days of purchase."))

    def test_ingest_needs_account(self):
        with self.assertRaises(NeedsSignIn):
            self.post("/policies/ingest", {"merchant": MID, "snapshot_text": self.new_page()}, "ingest_policy_snapshot")

    def test_ingest_review_publish_emits_event_and_subscriber_todo(self):
        reviewer = self.signed("reviewer")
        subscriber = self.signed("subscriber")
        self.post("/policies/subscribe", {"merchants": MID}, "subscribe_policy_changes", subscriber)
        ing = self.post("/policies/ingest", {"merchant": MID, "snapshot_text": self.new_page(), "fetched_at": "2026-12-13T09:00:00Z"},
                        "ingest_policy_snapshot", reviewer)
        self.assertFalse(ing["published"])
        draft = ing["drafts"][0]
        self.assertEqual(draft["review_status"], "pending_review")
        self.assertEqual(draft["diff"]["changed_fields"], ["return_window"])
        # before review the public lookup still answers from the old version
        self.assertEqual(self.lookup(merchant=MID, date="2026-12-25", channel="store")["data"]["record_version"], "2026-10-06")
        rev = self.post("/policies/review", {"merchant": MID, "version": draft["version"], "decision": "publish", "reviewer": "Reviewer A"},
                        "review_policy_version", reviewer)
        self.assertEqual(rev["results"][0]["decision"], "published")
        ev = self.kit.db.one("SELECT * FROM events WHERE type='policy.published'")
        payload = json.loads(ev["payload_json"])
        self.assertEqual(payload["merchant_id"], MID)
        self.assertEqual(payload["version"], "2026-12-20")
        self.assertEqual(payload["previous_version"], "2026-10-06")
        self.assertEqual(payload["changed_fields"], ["return_window"])
        audit = [r["action"] for r in self.kit.db.query("SELECT action FROM audit")]
        self.assertIn("policy_published", audit)
        self.assertIn("policy_ingested", audit)
        self.kit.run_queue()
        todos = self.kit.todos(subscriber)["today"]
        self.assertTrue(any(MID in t["title"] for t in todos))
        self.assertFalse(self.kit.todos(reviewer)["today"])
        new = self.lookup(merchant=MID, date="2026-12-25", channel="store")
        self.assertEqual(new["data"]["record_version"], "2026-12-20")
        old = self.lookup(merchant=MID, date="2026-12-01", channel="store")
        self.assertEqual(old["data"]["record_version"], "2026-10-06")
        self.assertEqual(old["data"]["effective_to"], "2026-12-19")
        aff = self.post("/policies/affected", {"merchant": MID, "previous_version": "2026-10-06", "new_version": "2026-12-20",
                                               "orders": [{"order_id": "o-1", "purchase_date": "2026-12-21"},
                                                          {"order_id": "o-2", "purchase_date": "2026-11-01"}]},
                        "explain_policy_change")
        by = {o["order_id"]: o for o in aff["data"]["orders"]}
        self.assertTrue(by["o-1"]["affected"])
        self.assertFalse(by["o-2"]["affected"])

    def test_withdraw_rolls_back_to_the_previous_version_and_notifies(self):
        reviewer = self.signed("reviewer")
        subscriber = self.signed("subscriber")
        self.post("/policies/subscribe", {"merchants": "harbor-and-pine"}, "subscribe_policy_changes", subscriber)
        with self.assertRaises(Exception):
            self.post("/policies/review", {"merchant": "harbor-and-pine", "version": "2026-11-15", "decision": "withdraw", "reviewer": "R"},
                      "review_policy_version", reviewer)
        out = self.post("/policies/review", {"merchant": "harbor-and-pine", "version": "2026-11-15", "decision": "withdraw",
                                             "reviewer": "R", "reason": "test: wrong window"}, "review_policy_version", reviewer)
        self.assertEqual(out["results"][0]["restored_version"], "2026-01-10")
        r = self.lookup(merchant="harbor-and-pine", date="2026-12-05")
        self.assertEqual(r["data"]["record_version"], "2026-01-10")
        hist = self.get("/policies/versions", {"merchant": "harbor-and-pine"}, "list_policy_versions")["versions"]
        self.assertIn("withdrawn", [v["review_status"] for v in hist])
        self.kit.run_queue()
        self.assertTrue(any("withdrawn" in t["title"] for t in self.kit.todos(subscriber)["today"]))
        self.assertIn("policy_withdrawn", [x["action"] for x in self.kit.db.query("SELECT action FROM audit")])

    def test_page_without_effective_date_cannot_be_published(self):
        reviewer = self.signed()
        text = self.new_page().replace("Effective December 20, 2026.\n", "")
        ing = self.post("/policies/ingest", {"merchant": MID, "snapshot_text": text}, "ingest_policy_snapshot", reviewer)
        d = ing["drafts"][0]
        self.assertIsNone(d["effective_from"])
        with self.assertRaises(Exception):
            self.post("/policies/review", {"merchant": MID, "version": d["version"], "decision": "publish", "reviewer": "R"},
                      "review_policy_version", reviewer)
        self.assertFalse(self.kit.db.query("SELECT * FROM events WHERE type='policy.published'"))

    def test_dead_page_ingest_is_inaccessible(self):
        reviewer = self.signed()
        out = self.post("/policies/ingest", {"merchant": MID, "snapshot_text": "", "fetch_status": 404}, "ingest_policy_snapshot", reviewer)
        self.assertEqual(out["outcome"], "inaccessible")
        self.assertEqual(set(out["fields"].values()), {"inaccessible"})

    def test_wording_only_change_publishes_no_new_version(self):
        reviewer = self.signed()
        text = (SNAP / f"{MID}.txt").read_text().replace("Effective October 6, 2026.", "Effective December 20, 2026.") + "\nThank you for shopping with us.\n"
        ing = self.post("/policies/ingest", {"merchant": MID, "snapshot_text": text}, "ingest_policy_snapshot", reviewer)
        self.assertEqual(ing["drafts"][0]["diff"]["changed_fields"], [])
        rev = self.post("/policies/review", {"merchant": MID, "version": ing["drafts"][0]["version"], "decision": "publish", "reviewer": "R"},
                        "review_policy_version", reviewer)
        self.assertEqual(rev["results"][0]["decision"], "no_new_version")


class SellerNoteAndDrill(Base):
    def test_seller_note_is_applied_beside_the_general_rule(self):
        r = self.post("/policies/seller-note", {"merchant": "loop-market", "date": "2026-12-05", "order_ref": "LM-1",
                                                "note_text": "Seller return note: You can request a return within 15 days of delivery, starting the day after delivery."},
                      "apply_seller_note")
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["data"]["order_specific"]["value"]["days"], 15)
        kinds = {e["kind"] for e in r["evidence"]}
        self.assertIn("seller_claim", kinds)

    def test_stale_source_freezes_results_and_keeps_history(self):
        r = self.lookup(merchant="cobalt-outfitters", date="2026-12-10", channel="store")
        self.assertIn(r["status"], ("ok", "to_confirm"))
        pin_clock("2027-03-01T12:00:00Z")
        drill = svc.stale_drill(self.kit, "cobalt-outfitters")
        self.assertEqual(drill["state"], "stale")
        self.assertIn(r["result_id"], [f["result_id"] if isinstance(f, dict) else f for f in drill["frozen"]])
        again = self.lookup(merchant="cobalt-outfitters", date="2026-12-10", channel="store")
        self.assertEqual(again["status"], "stale")
        self.assertEqual(len(again["data"]["fields"]), 8)
        self.assertTrue(again["evidence"])

    def test_source_switch_off_pauses(self):
        controls.switch_off(self.kit.db, "source:policybook:harbor-and-pine", "operator test")
        r = self.lookup(merchant="harbor-and-pine")
        self.assertEqual(r["status"], "paused")
        self.assertFalse(r["evidence"] and r["data"]["fields"])


class Cli(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-m", "decisionkit.policybook", *args], cwd=ROOT, capture_output=True, text=True, timeout=120)

    def test_help_and_demo(self):
        self.assertEqual(self.run_cli("--help").returncode, 0)
        out = self.run_cli("demo")
        self.assertEqual(out.returncode, 0, out.stderr)
        data = json.loads(out.stdout)
        self.assertEqual(data["7_inaccessible_page"]["field_statuses"], ["inaccessible"])

    def test_validate_cli_refuses_bad_file(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            bad = json.loads(json.dumps(store.versions(MID)[0]))
            bad["fields"]["return_window"]["evidence"] = []
            (tmp / "bad.json").write_text(json.dumps({"records": [bad]}))
            self.assertNotEqual(self.run_cli("validate", str(tmp / "bad.json")).returncode, 0)
            (tmp / "empty.json").write_text(json.dumps({"records": []}))
            self.assertNotEqual(self.run_cli("validate", str(tmp / "empty.json")).returncode, 0)
            (tmp / "good.json").write_text(json.dumps({"records": [store.versions(MID)[0]]}))
            self.assertEqual(self.run_cli("validate", str(tmp / "good.json")).returncode, 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
