# Store Policy Book failure list

Failures are traced in five stages (redacted input, model extraction, evidence location, rule decision, final display)
inside the evidence files: `evidence/policybook/<batch>.json` under `failures[].stages`. This page lists the classes
found and what the software does about each. Numbers live in the evidence files and
[test-report.md](test-report.md); they are not repeated here so they cannot drift.

## Found in the evaluation

| Class | Where it shows | Stage | What happens with rule checks |
|---|---|---|---|
| Model invents a quote (text not on the page) | `two-way.json` (injected `invented_quote`) | evidence | quote not found in the snapshot -> field `pending_review`, never published |
| Model changes a number (for example 30 -> 31 days) | `two-way.json` (injected `wrong_number`) | extraction | value re-derived from the quote differs -> `pending_review` |
| Model reads "not stated" as "not offered" | `two-way.json` (injected `not_stated_as_not_offered`) | extraction | `explicitly_not_offered` needs an exact quote -> `pending_review` |
| Model drops one side of a conflict | `two-way.json` (injected `drop_conflict`) | extraction | a passage on the page is not accounted for -> `pending_review` |
| Model offers the fetch date as the effective date | `two-way.json` (injected `fetch_date_as_effective`) | rule | effective date without a quote is discarded -> basis `unknown`, record stays pending |
| Model copies an instruction planted in page comments | `injections.json` `copied_malicious_content`, `two-way.json` `copy_injected` | evidence | quotes from the customer-comments section are refused -> `pending_review` |
| Page gone (404), timeout, sign-in wall | `injections.json` `dead_web_page`, 6 fictional stores | input | every group `inaccessible` with the reason; lookup status "Could not complete" |
| Automated access not permitted by site terms | 3 fictional stores | input | nothing fetched; every group `inaccessible` with the terms quote |
| Look-alike domain listed first | 3 fictional stores | input | rejected and recorded in `rejected_urls`; the official domain is used |
| No official page | 2 fictional stores | input | `inaccessible` ("no official policy page confirmed on the store's own domain") |
| Page has no effective date / only "last updated" | 12 fictional stores | rule | record held as a `pending-...` draft; lookup answers "to confirm" |
| Prompt-only arm shows unreadable pages as "not stated" | `two-way.json` `prompt_only_inaccessible_as_no` | display | the checked pipeline never reads a page it could not fetch |
| A later section of the page negates an earlier one (a FAQ says "Price adjustments are not available." after the price-adjustment section) | `injections.json` `cross_page_negation` | rule | both passages kept -> `conflicting`, no value chosen |
| Holiday range that crosses the year end (purchase Nov 20 to Jan 2) | `injections.json` `cross_year_date`; unit test `test_cross_year_holiday_unit` | rule | the season is placed in the right year on both sides of Jan 1 |

## Known limits (not failures of a test, but limits of what was tested)

- Agreement with truth is measured on pages written by the same template families the reader knows. A real page with
  unfamiliar wording would be sent to review (a safeguard flags policy-looking sentences no pattern matched); how often
  that happens on real pages is not measured.
- No human reviewer; review time was not measured.
- The spot check counts agreements only over sampled stores with a published record. Sampled stores whose page could
  not be read, and drafts that were never published, are reported on their own lines (their slots must read
  `inaccessible` or stay pending review) and are not part of the denominator.
- The simplified last-day calculation (`engine.window_end`) treats "combination not stated" holiday rules
  conservatively (earlier date) and marks such results `conservative`.

## Regression

Every failure class above has a unit test in `tests/test_policybook_pipeline.py`, `tests/test_policybook_service.py`
or `tests/test_policybook_fixes.py`.
