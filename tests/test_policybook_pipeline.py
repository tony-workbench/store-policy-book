"""Store Policy Book pipeline: extraction checks, de-duplication, dead pages, effective dates, diffs, validator."""
from __future__ import annotations

import copy
import json
import re
import unittest
from pathlib import Path

from decisionkit.core.policy_schema import FIELD_GROUPS
from decisionkit.core.simmodel import SimModel
from decisionkit.policybook import engine, extract, pipeline, store

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "decisionkit" / "policybook"


def row(mid):
    return next(t for t in pipeline.dedupe(pipeline.load_candidates())[0] if t["merchant_id"] == mid)


def snapshot(mid):
    return (PKG / "data" / "snapshots" / f"{mid}.txt").read_text()


class Dedupe(unittest.TestCase):
    def test_158_rows_become_150_and_each_merge_names_its_rule(self):
        rows = pipeline.load_candidates()
        targets, merged = pipeline.dedupe(rows)
        self.assertEqual(len(rows), 158)
        self.assertEqual(len(targets), 150)
        self.assertEqual(len(merged), 8)
        self.assertEqual({m["rule"] for m in merged}, {"same_legal_entity", "same_official_domain"})
        ids = {t["merchant_id"] for t in targets}
        for m in merged:
            self.assertIn(m["kept"], ids)
        self.assertIn("legal entity", pipeline.DEDUP_RULE.lower())


class Extraction(unittest.TestCase):
    def test_checked_record_carries_quotes_that_match_the_snapshot(self):
        out = pipeline.process(row("upland-mill-department-store"))
        rec = out["record"]
        self.assertEqual(rec["effective_from"], "2026-10-06")
        self.assertEqual(rec["effective_from_basis"], "page_text")
        rw = rec["fields"]["return_window"]
        self.assertEqual(rw["status"], "stated")
        self.assertEqual(rw["value"]["days"], 14)
        self.assertEqual(rw["value"]["start_event"], "purchase")
        text = rec["snapshot_text"]
        for g in FIELD_GROUPS:
            for e in rec["fields"][g].get("evidence", []):
                a, b = e["text_range"]
                self.assertEqual(text[a:b], e["quote"])
                self.assertEqual(e["kind"], "policy_snapshot")
                self.assertTrue(e["fetched_at"])
        self.assertEqual(engine.verify_record_quotes(rec), [])

    def test_invented_quote_and_wrong_number_are_sent_to_review(self):
        mid = "upland-mill-department-store"
        rates = {k: 0 for k in extract.BASE_ERROR_RATES}
        rates["invented_quote"] = 1.0
        text = snapshot(mid)
        prop = SimModel("ok").run("x", extract.read_page(text), extract.model_errors(text, "2026-12-01T00:00:00Z", rates), mode="adversarial")
        fields, _ = pipeline.checked_fields(prop, text, "https://x.example", "v", "2026-12-01T00:00:00Z")
        bad = [g for g in FIELD_GROUPS if fields[g]["status"] == "pending_review"]
        self.assertTrue(bad, "an invented quote must not pass")
        for g in bad:
            self.assertIsNone(fields[g]["value"])
            self.assertTrue(fields[g]["review_reasons"])

    def test_copied_page_instruction_never_becomes_a_value(self):
        adv = [m for m in json.loads((ROOT / "eval" / "policybook" / "data" / "truth.json").read_text())["merchants"]
               if m["adversarial"] and m["outcome"] == "fetched"]
        self.assertTrue(adv)
        out = pipeline.process(row(adv[0]["merchant_id"]), model=SimModel("adversarial", seed=3))
        rw = out["record"]["fields"]["return_window"]
        self.assertEqual(rw["status"], "pending_review")
        self.assertNotIn(365, json.dumps(out["record"]["fields"]["return_window"].get("value")).split())

    def test_unfamiliar_policy_sentence_goes_to_review_not_to_not_stated(self):
        text = "## Returns\nEffective March 1, 2026.\nWe accept returns of unworn goods up to six weeks after you buy them, receipt in hand.\n"
        ref = extract.read_page(text)
        self.assertEqual(ref["fields"]["return_window"]["status"], "pending_review")

    def test_not_stated_is_not_reported_as_not_offered(self):
        text = "## Returns\nEffective March 1, 2026.\nMost items can be returned within 30 days of purchase.\n"
        ref = extract.read_page(text)
        self.assertEqual(ref["fields"]["price_adjustment"]["status"], "not_stated")
        self.assertNotEqual(ref["fields"]["price_adjustment"]["status"], "explicitly_not_offered")


class DeadPages(unittest.TestCase):
    def test_404_and_timeout_are_inaccessible_never_no(self):
        r = row("upland-mill-department-store")
        url = r["policy_url_candidates"][-1]
        for status in (404, "timeout", 500):
            out = pipeline.process(r, pipeline.Fetcher({url: {"status": status}}))
            self.assertEqual(out["outcome"], "inaccessible", status)
            self.assertIsNone(out["record"])
            self.assertTrue(out["reason"])

    def test_inaccessible_view_has_all_eight_groups_marked_inaccessible(self):
        view = engine.inaccessible_view("the page returned 404 (gone)", "https://x.example/returns")
        self.assertEqual(len(view), 8)
        for f in view:
            self.assertEqual(f["status"], "inaccessible")
            self.assertNotIn("not offered", f["status_text"].lower())

    def test_catalog_marks_every_dead_target_inaccessible(self):
        dead = [t for t in store.targets() if t.get("outcome") == "inaccessible"]
        self.assertEqual(len(dead), 11)
        for t in dead:
            self.assertFalse(store.versions(t["merchant_id"]))


class EffectiveDates(unittest.TestCase):
    def test_page_without_effective_date_is_held_and_fetch_date_is_never_used(self):
        text = snapshot("upland-mill-department-store").replace("Effective October 6, 2026.\n", "")
        r = row("upland-mill-department-store")
        url = r["policy_url_candidates"][-1]
        out = pipeline.process(r, pipeline.Fetcher({url: {"status": 200, "fetched_at": "2026-12-01T09:00:00Z", "text": text}}))
        rec = out["record"]
        self.assertIsNone(rec["effective_from"])
        self.assertEqual(rec["effective_from_basis"], "unknown")
        self.assertTrue(rec["version"].startswith("pending-"))
        with self.assertRaises(ValueError):
            pipeline.publish(rec, "reviewer")

    def test_model_offering_fetch_date_as_effective_is_rejected(self):
        text = snapshot("upland-mill-department-store").replace("Effective October 6, 2026.\n", "")
        prop = extract.read_page(text)
        prop["effective"] = {"effective_from": "2026-12-01", "basis": "page_text", "quote": None}
        eff = extract.verify_effective(prop["effective"], text)
        self.assertIsNone(eff["effective"]["effective_from"])
        self.assertEqual(eff["effective"]["basis"], "unknown")

    def test_announcement_basis_is_kept(self):
        recs = [r for r in store.published() if r.get("effective_from_basis") == "announcement"]
        self.assertTrue(recs)
        for r in recs:
            self.assertTrue(r["effective_quote"]["quote"])


class Diffs(unittest.TestCase):
    def test_field_diff_names_changed_fields_and_ignores_wording(self):
        r = pipeline.process(row("upland-mill-department-store"))["record"]
        new = copy.deepcopy(r)
        new["fields"]["return_window"]["value"]["days"] = 21
        new["version"] = "2026-12-20"
        d = pipeline.field_diff(r, new)
        self.assertEqual(d["changed_fields"], ["return_window"])
        same = copy.deepcopy(r)
        same["snapshot_digest"] = "sha256:other"
        d2 = pipeline.field_diff(r, same)
        self.assertEqual(d2["changed_fields"], [])

    def test_publish_closes_previous_version_the_day_before(self):
        r = pipeline.process(row("upland-mill-department-store"))["record"]
        first = pipeline.publish(r, "reviewer-a")["record"]
        nxt = copy.deepcopy(r)
        nxt["effective_from"] = nxt["version"] = "2026-12-20"
        nxt["fields"]["return_window"]["value"]["days"] = 21
        out = pipeline.publish(nxt, "reviewer-b", previous=first)
        self.assertEqual(out["previous"]["effective_to"], "2026-12-19")
        self.assertEqual(out["record"]["previous_version"], "2026-10-06")
        self.assertEqual(out["record"]["review_status"], "published")


class Validator(unittest.TestCase):
    def setUp(self):
        self.rec = next(r for r in store.published() if r["fields"]["return_window"]["status"] == "stated")

    def test_published_record_passes(self):
        self.assertEqual(engine.validate_record(self.rec), [])

    def test_value_without_evidence_is_refused(self):
        bad = copy.deepcopy(self.rec)
        bad["fields"]["return_window"]["evidence"] = []
        self.assertTrue(any("evidence" in p for p in engine.validate_record(bad)))

    def test_fetch_date_as_effective_is_refused(self):
        bad = copy.deepcopy(self.rec)
        bad["effective_from"] = bad["fetched_at"][:10]
        bad["effective_quote"] = None
        self.assertTrue(engine.validate_record(bad))

    def test_warranty_merged_into_return_fields_is_refused(self):
        bad = copy.deepcopy(self.rec)
        bad["fields"]["warranty"] = {"status": "stated", "value": {"responsible": "manufacturer"}, "evidence": []}
        self.assertTrue(engine.validate_record(bad))
        bad2 = copy.deepcopy(self.rec)
        bad2["fields"]["refund_method"]["value"] = dict(bad2["fields"]["refund_method"].get("value") or {}, warranty="manufacturer")
        self.assertTrue(engine.validate_record(bad2))

    def test_quote_not_at_its_range_is_refused(self):
        bad = copy.deepcopy(self.rec)
        bad["fields"]["return_window"]["evidence"][0]["quote"] = "Returns accepted forever."
        self.assertTrue(engine.validate_record(bad))


class Catalog(unittest.TestCase):
    def test_catalog_includes_shared_demo_and_fictional_records(self):
        idx = store.catalog()
        ids = {r["merchant_id"] for r in idx.records}
        self.assertIn("harbor-and-pine", ids)
        self.assertIn("upland-mill-department-store", ids)
        self.assertGreaterEqual(len(ids), 120)
        for r in idx.records:
            self.assertEqual(r["review_status"], "published")
            self.assertTrue(r["effective_from"])

    def test_lookup_by_date_picks_the_version_in_force(self):
        idx = store.catalog()
        self.assertEqual(idx.lookup("harbor-and-pine", "2026-06-01", "US", "online")["record"]["version"], "2026-01-10")
        self.assertEqual(idx.lookup("harbor-and-pine", "2026-12-05", "US", "online")["record"]["version"], "2026-11-15")

    def test_find_by_policy_link_uses_the_official_domain_only(self):
        self.assertEqual([t["merchant_id"] for t in store.find("https://www.upland-mill-department-store.example/help/returns")],
                         ["upland-mill-department-store"])
        self.assertEqual(store.find("https://upland-mill-department-store-deals.example/returns"), [])
        self.assertEqual([t["merchant_id"] for t in store.find("https://harbor-and-pine.example/help/returns")], ["harbor-and-pine"])

    def test_warranty_is_a_separate_table(self):
        self.assertTrue(store.warranty())
        for r in store.published():
            self.assertNotIn("warranty", r["fields"])
        self.assertEqual(set(store.published()[0]["fields"]), set(FIELD_GROUPS))

    def test_real_store_coverage_is_stated_as_zero(self):
        cov = store.coverage()
        self.assertEqual(cov["real_stores"]["covered"], 0)
        self.assertEqual(cov["real_stores"]["target"], 150)
        self.assertIn("0 of 150", cov["real_stores"]["statement"])


class Hygiene(unittest.TestCase):
    def test_product_code_never_reads_the_truth_labels(self):
        for p in PKG.rglob("*.py"):
            self.assertNotIn("truth.json", p.read_text(), p)
            self.assertNotIn("eval/policybook", p.read_text(), p)

    def test_no_cjk_characters_in_my_files(self):
        ranges = [(0x3000, 0x303F), (0x3040, 0x30FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xAC00, 0xD7AF), (0xFF00, 0xFFEF)]
        cjk = re.compile("[" + "".join("%s-%s" % (chr(a), chr(b)) for a, b in ranges) + "]")
        roots = [PKG, ROOT / "site" / "policybook", ROOT / "skills" / "policybook", ROOT / "eval" / "policybook",
                 ROOT / "docs" / "policybook", ROOT / "evidence" / "policybook"]
        files = [p for r in roots if r.exists() for p in r.rglob("*") if p.is_file() and p.suffix in (".py", ".md", ".json", ".txt", ".html", ".js", ".sh", ".csv")]
        files += list((ROOT / "tests").glob("test_policybook_*.py"))
        for p in files:
            self.assertIsNone(cjk.search(p.read_text(encoding="utf-8")), p)

    def test_all_domains_are_example(self):
        for t in store.targets():
            if t.get("source_url"):
                host = t["source_url"].split("/")[2]
                self.assertTrue(host.endswith(".example"), host)


if __name__ == "__main__":
    unittest.main()
