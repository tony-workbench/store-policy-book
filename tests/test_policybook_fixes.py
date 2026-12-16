"""Store Policy Book regression tests for the audit fixes: category exclusions and non-returnable categories, the earlier
deadline when day one is not stated, the validator's quote and effective-date checks (also for exports without the page
text), webhook delivery for subscriptions, the reviewer role, a runnable sandbox curl, the schema.org mapping, warranty
versions, the coverage evaluation state, lookup metrics, cross-year dates and the page script's entry points."""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import decisionkit.policybook.service as svc
from decisionkit.core.ids import pin_clock
from decisionkit.policybook import build, cli, engine, extract, store

from test_policybook_service import MID, Base

ROOT = Path(__file__).resolve().parents[1]


def _record(**rw):
    """A minimal stated record for the date rules."""
    empty = {"status": "not_stated", "value": None, "evidence": []}
    fields = {g: dict(empty) for g in ("return_window", "category_exceptions", "holiday_extension", "membership_extension",
                                       "non_returnable", "price_adjustment", "refund_method", "return_fees")}
    v = {"days": 45, "start_event": "purchase", "first_day_counts": None, "day_type": "calendar", "final_action": "request"}
    v.update(rw)
    fields["return_window"] = {"status": "stated", "value": v, "evidence": []}
    return {"merchant_id": "test-store", "merchant_name": "Test Store", "fields": fields}


class Exclusions(unittest.TestCase):
    """P5.3: group 02 carries exclusions (and final_action); group 05 fills categories."""

    def test_reader_keeps_exclusions_and_final_action(self):
        page = ("Return policy\nEffective March 1, 2026.\nMost items can be returned within 30 days of purchase.\n"
                "Electronics must be shipped back within 15 days of delivery, excluding gaming consoles and drones.\n"
                "Final sale items include swimwear and earrings.\nFinal sale items cannot be returned.\n")
        f = extract.read_page(page)
        ce = f["fields"]["category_exceptions"]
        self.assertEqual(ce["status"], "stated")
        e = ce["value"][0]
        self.assertEqual(e["category"], "electronics")
        self.assertEqual(e["days"], 15)
        self.assertEqual(e["exclusions"], ["gaming consoles", "drones"])
        self.assertEqual(e["final_action"], "ship")
        nr = f["fields"]["non_returnable"]
        self.assertEqual(nr["status"], "stated")
        fs = next(x for x in nr["value"] if x["label"] == "final sale")
        self.assertEqual(fs["categories"], ["swimwear", "earrings"])

    def test_catalog_has_exclusions_and_categories(self):
        recs = store.load()["records"]   # the fictional catalog (the shared demo records are not built here)
        ce = [e for r in recs if r["fields"]["category_exceptions"]["status"] == "stated" for e in r["fields"]["category_exceptions"]["value"]]
        nr = [e for r in recs if r["fields"]["non_returnable"]["status"] == "stated" for e in r["fields"]["non_returnable"]["value"]]
        self.assertTrue(ce and nr)
        self.assertTrue(all("exclusions" in e and "final_action" in e for e in ce))
        self.assertTrue(any(e["exclusions"] for e in ce))
        self.assertTrue(any(e["final_action"] for e in ce))
        self.assertTrue(all("categories" in e and "condition" in e for e in nr))
        self.assertTrue(any(e["categories"] and e["categories"] != [e["label"]] for e in nr))

    def test_window_honors_exclusions_and_categories(self):
        r = _record(days=30, first_day_counts=True)
        r["fields"]["category_exceptions"] = {"status": "stated", "evidence": [], "value": [
            {"category": "electronics", "days": 15, "start_event": "purchase", "exclusions": ["drones"], "final_action": None}]}
        r["fields"]["non_returnable"] = {"status": "stated", "evidence": [], "value": [
            {"label": "final sale", "categories": ["swimwear"], "condition": None, "exceptions": []}]}
        order = {"purchase_date": "2026-12-01", "category": "electronics"}
        self.assertEqual(engine.window_end(r, order)["date"], "2026-12-15")
        self.assertEqual(engine.window_end(r, dict(order, tags=["drones"]))["date"], "2026-12-30")
        self.assertFalse(engine.window_end(r, {"purchase_date": "2026-12-01", "category": "swimwear"})["returnable"])


class DayOne(unittest.TestCase):
    """P5.7: when the page does not say whether day one counts, the earlier deadline is the conservative one."""

    def test_unknown_day_one_gives_the_earlier_deadline(self):
        w = engine.window_end(_record(first_day_counts=None), {"purchase_date": "2026-12-06"})
        self.assertEqual(w["date"], "2027-01-19")
        self.assertEqual(w["certainty"], "conservative")
        self.assertTrue(any("earlier deadline" in x for x in w["reasons"]))

    def test_stated_day_one(self):
        self.assertEqual(engine.window_end(_record(first_day_counts=True), {"purchase_date": "2026-12-06"})["date"], "2027-01-19")
        self.assertEqual(engine.window_end(_record(first_day_counts=False), {"purchase_date": "2026-12-06"})["date"], "2027-01-20")

    def test_cross_year_holiday_unit(self):
        """P10.4: a holiday range that crosses the year boundary computes in the right year."""
        r = _record(days=30, first_day_counts=True)
        r["fields"]["holiday_extension"] = {"status": "stated", "evidence": [], "value": {
            "purchase_from": "11-20", "purchase_to": "01-02", "fixed_deadline": "01-31", "combine": "later_of"}}
        self.assertEqual(engine.window_end(r, {"purchase_date": "2026-12-28"})["date"], "2027-01-31")
        self.assertEqual(engine.window_end(r, {"purchase_date": "2027-01-01"})["date"], "2027-01-31")
        out = engine.window_end(r, {"purchase_date": "2027-01-10"})
        self.assertNotIn("holiday_extension", out["basis"])
        self.assertEqual(out["date"], "2027-02-08")
        earlier = engine.window_end(r, {"purchase_date": "2026-01-01"})
        self.assertEqual(earlier["date"], "2026-01-31")


class Validator(unittest.TestCase):
    """P5.9: values and effective dates must match their quotes, and exports without page text are still checked."""

    def setUp(self):
        self.rec = copy.deepcopy(next(r for r in store.published() if r.get("effective_quote") and r.get("snapshot_text")
                                      and r["fields"]["return_window"]["status"] == "stated" and r.get("effective_from_basis") == "page_text"))

    def test_published_record_is_valid(self):
        self.assertEqual(engine.validate_record(self.rec), [])

    def test_effective_date_must_match_its_quote(self):
        bad = copy.deepcopy(self.rec)
        bad["effective_from"] = (bad.get("fetched_at") or "2026-12-01")[:10]
        self.assertTrue(any("does not match the date stated in effective_quote" in p for p in engine.validate_record(bad)))

    def test_value_must_match_its_quote(self):
        bad = copy.deepcopy(self.rec)
        bad["fields"]["return_window"]["value"]["days"] = 999
        self.assertTrue(engine.validate_record(bad))

    def test_export_without_snapshot_is_checked_against_the_stored_snapshot(self):
        exp = engine.public_record(copy.deepcopy(self.rec))
        self.assertNotIn("snapshot_text", exp)
        self.assertTrue(engine.validate_record(exp), "an export with no page text must not pass unchecked")
        lookup = store.snapshot_lookup()
        self.assertEqual(engine.validate_record(exp, lookup), [])
        exp["fields"]["return_window"]["value"]["days"] = 999
        self.assertTrue(engine.validate_record(exp, lookup))

    def test_snapshot_text_must_match_its_digest(self):
        bad = copy.deepcopy(self.rec)
        bad["snapshot_text"] = bad["snapshot_text"] + " "
        self.assertTrue(engine.validate_record(bad))


class _Hook(BaseHTTPRequestHandler):
    log = []
    fail_first = 0

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        type(self).log.append({"body": body, "sig": self.headers.get("X-Policybook-Signature")})
        code = 500 if len(type(self).log) <= type(self).fail_first else 200
        self.send_response(code)
        self.end_headers()

    def log_message(self, *a):
        pass


class Webhooks(Base):
    """P5.9: subscribers can register a (local, simulated) webhook; deliveries are logged and retried."""

    def setUp(self):
        super().setUp()
        _Hook.log = []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Hook)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/hook"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        super().tearDown()

    def _publish(self):
        reviewer = self.signed("reviewer")
        text = (Path(store.__file__).parent / "data" / "snapshots" / f"{MID}.txt").read_text()
        text = text.replace("Effective October 6, 2026.", "Effective December 20, 2026.").replace(
            "Most items can be returned within 14 days of purchase.", "Most items can be returned within 21 days of purchase.")
        ing = self.post("/policies/ingest", {"merchant": MID, "snapshot_text": text, "fetched_at": "2026-12-13T09:00:00Z"},
                        "ingest_policy_snapshot", reviewer)
        self.post("/policies/review", {"merchant": MID, "version": ing["drafts"][0]["version"], "decision": "publish"},
                  "review_policy_version", reviewer)

    def _deliveries(self, tok):
        return self.get("/policies/webhook-deliveries", {}, "list_policy_webhook_deliveries", tok)["deliveries"]

    def test_remote_url_is_refused(self):
        sub = self.signed("subscriber", reviewer_role=False)
        with self.assertRaises(Exception):
            self.post("/policies/subscribe", {"merchants": MID, "webhook_url": "https://hooks.example/x"}, "subscribe_policy_changes", sub)

    def test_delivery_is_signed_logged_and_retried(self):
        _Hook.fail_first = 1
        sub = self.signed("subscriber", reviewer_role=False)
        out = self.post("/policies/subscribe", {"merchants": MID, "webhook_url": self.url}, "subscribe_policy_changes", sub)
        secret = out["webhook"]["secret"]
        listed = self.get("/policies/subscriptions", {}, "list_policy_subscriptions", sub) if any(
            e.path == "/policies/subscriptions" for e in svc.PRODUCT.endpoints) else None
        if listed:
            self.assertNotIn(secret, json.dumps(listed))
        self._publish()
        self.kit.run_queue()   # policy.published -> to-do and the delivery job
        self.kit.run_queue()   # the delivery job's first attempt
        d = self._deliveries(sub)
        self.assertEqual(len(d), 1)
        self.assertEqual(d[0]["state"], "retrying")
        self.assertEqual(d[0]["attempts"][0]["status"], 500)
        pin_clock("2026-12-13T12:05:00Z")
        self.kit.run_queue()
        d = self._deliveries(sub)
        self.assertEqual(d[0]["state"], "delivered")
        self.assertEqual([a["status"] for a in d[0]["attempts"]], [500, 200])
        last = _Hook.log[-1]
        self.assertEqual(last["sig"], "sha256=" + hmac.new(secret.encode(), last["body"], hashlib.sha256).hexdigest())
        self.assertEqual(json.loads(last["body"])["payload"]["merchant_id"], MID)
        self.assertTrue(any(MID in t["title"] for t in self.kit.todos(sub)["today"]), "the in-app to-do is still made")

    def test_failure_after_max_attempts_makes_a_todo(self):
        _Hook.fail_first = 99
        sub = self.signed("subscriber", reviewer_role=False)
        self.post("/policies/subscribe", {"merchants": MID, "webhook_url": self.url}, "subscribe_policy_changes", sub)
        self._publish()
        for minute in range(0, 10):
            pin_clock(f"2026-12-13T12:{minute:02d}:30Z")
            self.kit.run_queue()
        d = self._deliveries(sub)[0]
        self.assertEqual(d["state"], "failed")
        self.assertEqual(len(d["attempts"]), svc.WEBHOOK_MAX_ATTEMPTS)
        self.assertTrue(any("webhook failed" in t["title"] for t in self.kit.todos(sub)["today"]))


class ReviewerRole(Base):
    """P5.6: publishing needs the reviewer role; the reviewer is recorded from the session."""

    def test_signed_in_account_without_role_cannot_publish(self):
        other = self.signed("someone", reviewer_role=False)
        with self.assertRaises(PermissionError):
            self.post("/policies/review", {"merchant": "harbor-and-pine", "version": "2026-11-15", "decision": "withdraw",
                                           "reason": "x"}, "review_policy_version", other)

    def test_reviewer_is_taken_from_the_session_not_the_payload(self):
        rev = self.signed("rita")
        out = self.post("/policies/review", {"merchant": "harbor-and-pine", "version": "2026-11-15", "decision": "withdraw",
                                             "reason": "test", "reviewer": "Somebody Else"}, "review_policy_version", rev)
        self.assertTrue(out["reviewer"].startswith("rita "))
        self.assertNotIn("Somebody Else", json.dumps(out))

    def test_revoked_role_cannot_publish(self):
        tok = self.signed("rita")
        store.revoke_reviewer(self.kit.db, "rita")
        with self.assertRaises(PermissionError):
            self.post("/policies/review", {"merchant": "harbor-and-pine", "version": "2026-11-15", "decision": "withdraw",
                                           "reason": "x"}, "review_policy_version", tok)

    def test_catalog_includes_runtime_published_versions(self):
        """Return By reads store.catalog(kit); a version published at run time must be in it."""
        rev = self.signed("rita")
        text = (Path(store.__file__).parent / "data" / "snapshots" / f"{MID}.txt").read_text()
        text = text.replace("Effective October 6, 2026.", "Effective December 20, 2026.").replace(
            "Most items can be returned within 14 days of purchase.", "Most items can be returned within 21 days of purchase.")
        ing = self.post("/policies/ingest", {"merchant": MID, "snapshot_text": text}, "ingest_policy_snapshot", rev)
        self.post("/policies/review", {"merchant": MID, "version": ing["drafts"][0]["version"], "decision": "publish"},
                  "review_policy_version", rev)
        self.assertIn("2026-12-20", [r["version"] for r in store.catalog(self.kit).records if r["merchant_id"] == MID]
                      if hasattr(store.catalog(self.kit), "records") else
                      [r["version"] for r in store.published(self.kit) if r["merchant_id"] == MID])
        lk = store.catalog(self.kit).lookup(MID, "2026-12-25", "US", "store", "first_party")
        self.assertEqual(lk["record"]["version"], "2026-12-20")
        aff = self.post("/policies/affected", {"merchant": MID, "previous_version": "2026-10-06", "new_version": "2026-12-20",
                                               "orders": [{"order_id": "o-1", "purchase_date": "2026-12-21"}]}, "explain_policy_change")
        self.assertTrue(aff["data"]["orders"][0]["affected"])


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@unittest.skipUnless(shutil.which("curl") and shutil.which("sh"), "curl and sh are needed to run the printed command")
class SandboxCurl(unittest.TestCase):
    """P11.3: the sandbox curl lines carry the Bearer header and run as printed against a local server."""

    def test_printed_command_runs(self):
        port = _free_port()
        home = tempfile.mkdtemp()
        env = dict(os.environ, DK_HOME=home, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(ROOT))
        proc = subprocess.Popen([sys.executable, "-m", "decisionkit", "serve", "--port", str(port), "--host", "127.0.0.1"],
                                cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for _ in range(100):
                try:
                    opener.open(urllib.request.Request(f"http://127.0.0.1:{port}/api/session/anonymous", data=b"{}", method="POST"), timeout=1)
                    break
                except Exception:  # noqa: BLE001 - server still starting
                    time.sleep(0.1)
            cmd = cli.sandbox_curl(f"http://127.0.0.1:{port}")
            self.assertIn('-H "Authorization: Bearer $TOKEN"', cmd)
            out = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, timeout=30,
                                 env=dict(env, NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost"))
            self.assertEqual(out.returncode, 0, out.stderr)
            body = json.loads(out.stdout)
            self.assertEqual(body["product"], "policybook")
            self.assertEqual(body["data"]["merchant_id"], "cobalt-outfitters")
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            shutil.rmtree(home, ignore_errors=True)

    def test_page_shows_the_same_lines(self):
        import html
        page = (ROOT / "site" / "policybook" / "index.html").read_text()
        self.assertIn(html.escape(cli.sandbox_curl(), quote=False), page)
        self.assertIn("Authorization", cli.sandbox()["http"])


class SchemaOrg(unittest.TestCase):
    """P5.10 / P13.2: per-category policies and a seasonal override for every year that applies."""

    def test_non_returnable_categories_and_exceptions_get_their_own_policies(self):
        r = next(r for r in store.published() if r["fields"]["non_returnable"]["status"] == "stated"
                 and r["fields"]["category_exceptions"]["status"] == "stated")
        doc = engine.to_schema_org(r)
        nodes = doc["x-policybook-category-policies"]
        nr_cats = {c for e in r["fields"]["non_returnable"]["value"] for c in (e.get("categories") or [e["label"]])}
        not_permitted = {n["additionalProperty"][0]["value"] for n in nodes
                         if n.get("returnPolicyCategory") == "https://schema.org/MerchantReturnNotPermitted"}
        self.assertEqual(not_permitted, nr_cats)
        ce_cats = {e["category"] for e in r["fields"]["category_exceptions"]["value"]}
        finite = {n["additionalProperty"][0]["value"] for n in nodes
                  if n.get("returnPolicyCategory") == "https://schema.org/MerchantReturnFiniteReturnWindow"}
        self.assertTrue(ce_cats <= finite)
        mapping = doc["x-policybook-mapping"]["mapped"]
        self.assertIn("ext:", mapping["category_exceptions"])
        self.assertIn("x-policybook-category-policies", mapping["non_returnable"])

    def test_holiday_override_for_every_year(self):
        r = _record()
        r.update(merchant_name="Test Store", version="2026-01-01", effective_from="2026-01-01", effective_to=None, region="US",
                 channel_scope=["online"], source_url="https://test-store.example/returns")
        r["fields"]["holiday_extension"] = {"status": "stated", "evidence": [], "value": {
            "purchase_from": "11-20", "purchase_to": "01-02", "fixed_deadline": "01-31", "combine": "later_of"}}
        ov = engine.to_schema_org(r)["returnPolicySeasonalOverride"]
        starts = [o["startDate"] for o in ov]
        self.assertEqual(starts, ["2025-11-20", "2026-11-20", "2027-11-20", "2028-11-20"])
        self.assertEqual(ov[1]["endDate"], "2027-01-02")
        self.assertEqual(ov[1]["merchantReturnDays"], "2027-01-31")
        r["effective_to"] = "2026-12-31"
        ov = engine.to_schema_org(r)["returnPolicySeasonalOverride"]
        self.assertEqual([o["startDate"] for o in ov], ["2025-11-20", "2026-11-20"])
        r["effective_from"] = "2026-01-10"   # the season that ended 2026-01-02 no longer applies
        ov = engine.to_schema_org(r)["returnPolicySeasonalOverride"]
        self.assertEqual([o["startDate"] for o in ov], ["2026-11-20"])


class Warranty(unittest.TestCase):
    """P5.11: warranty rows follow page changes; unreadable stores get an inaccessible row."""

    def test_unreadable_stores_have_inaccessible_rows(self):
        dead = [t["merchant_id"] for t in store.targets() if t.get("outcome") == "inaccessible"]
        rows = {w["merchant_id"]: w for w in store.warranty() if w["status"] == "inaccessible"}
        self.assertTrue(dead)
        self.assertEqual(set(dead), set(rows))

    def test_changed_pages_get_a_new_warranty_row(self):
        data = store.load()
        changed = [c for c in data["changes"] if c.get("decision") == "published"]
        self.assertTrue(changed)
        for c in changed:
            rows = [w for w in data["warranty"] if w["merchant_id"] == c["merchant_id"]]
            self.assertIn(c["to_version"], [w["version"] for w in rows])
            self.assertEqual(sum(1 for w in rows if not w.get("effective_to")), 1)

    def test_reversion_rule(self):
        rows = [{"merchant_id": "m", "version": "2026-01-01", "status": "stated", "value": {"responsible": "manufacturer"}, "effective_to": None}]
        new = {"merchant_id": "m", "version": "2026-06-01", "status": "stated", "value": {"responsible": "store_then_manufacturer"}}
        self.assertEqual(build.reversion_warranty(rows, new, None, "2026-06-02T00:00:00Z"), "new_version")
        self.assertEqual(rows[0]["effective_to"], "2026-06-01")
        self.assertEqual(build.reversion_warranty(rows, dict(new), None, "2026-06-03T00:00:00Z"), "rechecked_no_change")


class CoverageAndMetrics(Base):
    def test_missing_or_empty_evidence_is_pending(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            self.assertEqual(svc.evaluation_status(tmp / "nope.json")["status"], "Pending evaluation")
            (tmp / "zero.json").write_text(json.dumps({"denominator": 0, "measured": {"spot_slots": 0}}))
            self.assertEqual(svc.evaluation_status(tmp / "zero.json")["status"], "Pending evaluation")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertEqual(self.get("/policies/coverage", {}, "view_policy_coverage")["evaluation"]["status"], "evaluated")

    def test_lookup_records_completion_and_next_use(self):
        self.lookup(merchant="harbor-and-pine", date="2026-12-05")
        names = [r["name"] for r in self.kit.db.query("SELECT name FROM metrics WHERE product='policybook'")]
        self.assertTrue(any(n in ("completion", "task_completed") for n in names), names)
        self.assertNotIn("next_use", names)
        self.lookup(merchant="cobalt-outfitters", date="2026-12-10", channel="store")
        names = [r["name"] for r in self.kit.db.query("SELECT name FROM metrics WHERE product='policybook'")]
        self.assertIn("next_use", names)


class PageScript(unittest.TestCase):
    """P2.3, P2.5, P2.10: the page handles ?from=home, ?result=<id> and shows what changed after a correction."""

    JS = (ROOT / "site" / "policybook" / "policybook.js").read_text()

    def test_entry_points_and_change_list_are_wired(self):
        self.assertIn('params.get("from") === "home"', self.JS)
        self.assertIn('sessionStorage.getItem("dk.handoff")', self.JS)
        self.assertIn('params.get("result")', self.JS)
        self.assertIn('"/results/" + encodeURIComponent(id)', self.JS)
        self.assertIn("render(out.result, out)", self.JS)
        self.assertIn("What changed after your correction", self.JS)

    @unittest.skipUnless(shutil.which("node"), "node is needed to run the page helper")
    def test_merchant_is_taken_from_home_text(self):
        start = self.JS.index("function merchantFromText")
        end = self.JS.index("\n  }\n", start) + 4
        fn = self.JS[start:end]
        script = fn + "\nconsole.log(JSON.stringify([merchantFromText('What is the return policy of Cobalt Outfitters?'), " \
                      "merchantFromText('see https://www.harbor-and-pine.example/returns please'), merchantFromText('cobalt outfitters')]));"
        out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), ["Cobalt Outfitters", "https://www.harbor-and-pine.example/returns", "cobalt outfitters"])


if __name__ == "__main__":
    unittest.main()
