# Plan verification

One row per plan item in `docs/checklist.md` (54 items: page 5, Store Policy Book, and the shared pages 1, 2 and 8 to 13), each checked against the code in this repository.
Statuses:

- **Met**: built, and checked here by reading the code and running the tests or commands named in the row.
- **Simulated**: built and tested against a local stand-in, because the real service needs a key, an account, network
  access, real people or real stores.
- **Not doable here**: the part that is left needs something this environment cannot provide (the reason is given).
- **In another repository**: the item belongs to another of the five tools and is checked in that tool's repository;
  the row says which and how this repository handles its side.
- **Gap**: not met by the current code; the row says what is missing.

Date checked: 2026-12-14.

The plan's numbers are targets, not results. Every measured number below is copied from `evidence/policybook/claims.json` (and the evidence file it points to); where a measured result falls short of a plan target, the row says so.

How it was checked: `./verify.sh` on a fresh copy of this repository (six steps: 200 tests, `eval/policybook/check.sh` rerun with the result compared byte for byte against the committed evidence, `python3 -m decisionkit validate` (19 claims, 4 evidence files, 1 marked doc lines in `docs/policybook/*.md`, 4 markers in `README.md`), the demo, the drills that apply, and an English-only scan), on Python 3.13 and on Python 3.9. Pages in a browser: `scripts/screens.py` opens all 7 pages of this repository at a 1440 x 900 page with the rules listed in the README; the cloud dry run (`tests/mac_dry_run.py`, see `evidence/mac-dry-run.json`) runs `run_on_mac.sh` against a stand-in browser and puts back every kind of fault the earlier real-browser rounds found. Real Chrome on the Mac (round 5, 2026-12-14) passed for this repository: every page, with each screenshot looked at; the repository was made public after it. The fixes since then (price table, simulated parts named per tool) were checked by the cloud dry run and go to the next Mac round.

Page 5 rows are carried over from the five-tool repository, where they were checked on the same code; their tests are in this repository and run in step 1.

**Counts: Met 34, Simulated 17, Not doable here 1, In another repository 2, Gap 0.**

## Page 1 · Portfolio

| ID | Status | Where built | How checked |
|---|---|---|---|
| P1.1 | Met | `decisionkit/policybook/` (`service.py`, `cli.py`, `__main__.py`), page `site/policybook/`, `skills/policybook/SKILL.md`; the other four tools are their own repositories | `python3 -m decisionkit.policybook demo` exits 0 and `test_policybook_service` passes (step 1 of `./verify.sh`); the four other tools are checked in their repositories. |
| P1.2 | Met | `decisionkit/cases.py:case_a`; `core/dossier.py` hand-offs; `core/handoff_file.py`; committed files in `handoffs/`; `site/dossier/` download and open | The five-tool path runs across five repositories through hand-off files: `test_integration.LinkedCases.test_case_a_five_handoffs` checks the part this tool does, that its written files equal the committed ones and that the files it reads are taken; `test_handoff_file` checks export, import, digest and the second yes. |
| P1.3 | Met | Case A step 03 in `decisionkit/cases.py` | `python3 -m decisionkit.cases` prints step 03; the other steps run in their own repositories from the committed hand-off files. |
| P1.4 | Met | Store Policy Book: records with version, scope and quote | `test_policybook_service` passes. |
| P1.5 | Met | `site/assets/app.js` (`PRODUCTS`, `header()`), called by every page | Every page script calls `header(...)`; the header names this tool and links the other four to their repositories. |
| P1.6 | Met | This repository holds only Store Policy Book plus the shared `core/` and `shared/` packages | `./verify.sh` passes on a fresh copy with no other tool present; `python3 -m decisionkit.policybook demo` exits 0. |
| P1.7 | Met | Footer and `site/status.html` list simulated parts; `decisionkit/validate.py` ties claims to evidence | `test_server` passes; every evidence file names its simulated model and sample source; `python3 -m decisionkit validate` passes. |

## Page 2 · User experience

| ID | Status | Where built | How checked |
|---|---|---|---|
| P2.1 | Met | `site/index.html` ("What do you have?", Take a photo, Choose a file, Paste text), `server.py`, `router.py` | `test_core.Routing` passes; recognition is the simulated `simocr`; input for another tool is routed to that tool's repository (`installed: false`). |
| P2.2 | Met | `core/accounts.py`, `POST /session/open`, `/session/trial` | `test_platform_accounts.DeviceSyncHttp` and `test_core.Workspaces` pass; an anonymous call returns the full result and asks for sign-in only to save. |
| P2.3 | Met | `router.py` and the page hand-off through `sessionStorage` | `test_core.Routing` passes; a route to a tool that is not installed returns its repository address. |
| P2.4 | Met | `site/index.html` ("To handle today", "Already handled"), `core/reminders.py` | `test_core.Jobs` and `test_policybook_service` pass. |
| P2.5 | Met | `core/dossier.py`, `site/dossier/` (attach a saved result, download and open hand-off files) | `test_core.Handoffs` and `test_handoff_file.RoundTrip` pass. |
| P2.6 | Met | `core/dossier.py` (`HANDOFF_FIELDS`, propose, accept), `core/handoff_file.py` (import asks again) | `test_core.Handoffs` and `test_handoff_file.Import` pass: only listed fields, only after yes, declined files pass nothing, changed files refused. |
| P2.7 | Met | `site/assets/app.css` (mobile first, wider grids from 900 px), exports of the tool's results | `scripts/screens.py` rules and `tests/test_screens_layout.py`; the cloud dry run checks every page at 1440 x 900 with a stand-in browser. |
| P2.8 | Met | Badges carry text (`app.js` `badge()`), `:focus-visible`, skip link, `.sr-file` inputs | `tests/test_site_style.py` passes. |
| P2.9 | Met | `site/assets/app.js` `drafts`, bound on home and the tool's page | `tests/test_site_style.py` passes; the error text says the draft is kept. |
| P2.10 | Met | `core/kit.py:Toolkit.correct`; change list on the tool's page | `test_policybook_service` correction tests pass. |

## Page 5 · Store Policy Book

| ID | Status | Where built | How checked |
|---|---|---|---|
| P5.1 | Simulated | `policybook/service.py` (search, export, subscribe, look up), `store.py`, `site/policybook/`, `cli.py` | `test_policybook_service.VersionsAndExports.test_search`, `test_exports_json_csv_jsonld` OK. The library holds 150 fictional stores; real-store coverage is 0 of 150 (claim policybook#0). |
| P5.2 | Simulated | `build.coverage()`, coverage panel first on the page | `test_policybook_service.test_coverage_shows_zero_real_stores_first`, `test_policybook_pipeline.test_real_store_coverage_is_stated_as_zero` OK. 150 targets x 8 groups on fictional data. |
| P5.3 | Met | `policybook/extract.py` (`assemble`, all 8 groups incl. category exceptions with exclusions and final action), `core/policy_schema.py`, `docs/policybook/data-dictionary.md` | `test_policybook_fixes.Exclusions` (reader keeps exclusions and final action, catalog has them, window honours them) OK. |
| P5.4 | Simulated | `pipeline.dedupe`/`DEDUP_RULE`, `confirm_official`, `permitted_use`, fetch log | `test_policybook_pipeline.Dedupe`, `Catalog.test_find_by_policy_link_uses_the_official_domain_only` OK; claim policybook#9 (8 of 8 duplicates merged). Pages are local fictional snapshots. |
| P5.5 | Simulated | `pipeline._evidence`/`process`, `extract.verify_effective`, `pipeline.publish` | `test_policybook_pipeline.EffectiveDates` OK; claim policybook#8 (12 undated pages held). Reviewer is labelled simulated (no human reviewer). |
| P5.6 | Met | `pipeline.field_diff`, `service.ingest`/`review`/`_withdraw`/`list_versions`/`diff_versions`; reviewer role from the session | `test_policybook_service.ReviewAndPublish`, `test_policybook_fixes.ReviewerRole` OK. |
| P5.7 | Met | `engine.affected`, `/policies/affected` (each order given is marked affected or not, with the change and the reason); a newly published version reaches Return By as `policy_version` in the hand-off file, and Return By's own re-evaluation of saved orders is checked in its repository | `test_policybook_service.ReviewAndPublish.test_ingest_review_publish_emits_event_and_subscriber_todo` (order o-1 affected, o-2 not), `test_policybook_fixes.ReviewerRole.test_catalog_includes_runtime_published_versions`, `test_handoff_file.Export` OK. |
| P5.8 | Met | `core/policy_schema.STATUS`, `extract.assemble`, `engine.STATUS_TEXT` | `test_policybook_pipeline.test_not_stated_is_not_reported_as_not_offered`, `DeadPages` OK; claim policybook#7 (0 inaccessible slots reported as anything else). |
| P5.9 | Simulated | `service.export` (JSON, CSV, JSON-LD), `GET /policies`, subscriptions with signed webhooks, `engine.validate_records`, `cli validate`, `skills/policybook/scripts/validate.py` | `test_policybook_fixes.Validator` (effective date must match its quote, value must match its quote, export checked against stored snapshot) and `Webhooks` (signed, retried, to-do after max attempts) OK. Webhooks go to local receivers only; remote URLs are refused. |
| P5.10 | Met | `engine.to_schema_org`, `SCHEMA_ORG_MAP`, `GET /policies/schemaorg` | `test_policybook_fixes.SchemaOrg` (non-returnable categories and exceptions get their own policies; holiday override for every year) OK. |
| P5.11 | Met | Separate `warranty` table, `GET /policies/warranty`, validator refusal | `test_policybook_pipeline.test_warranty_is_a_separate_table`, `test_warranty_merged_into_return_fields_is_refused`, `test_policybook_fixes.Warranty` OK. |

## Page 8 · Linked cases

| ID | Status | Where built | How checked |
|---|---|---|---|
| P8.1 | Met | `decisionkit/cases.py:case_a`, `handoffs/` | `python3 -m decisionkit.cases`: step 03 first and third party separate, start event missing, seller note added; reads the Haggle file and writes the file for Return By; `test_integration.LinkedCases.test_case_a_five_handoffs` passes. The other steps run in their repositories from the same committed files. The model, store pages and webhook delivery are stand-ins inside a fictional case. |
| P8.2 | In another repository | Fine Print (https://github.com/tony-workbench/fine-print) | Case B is a contract on its own; `python3 -m decisionkit.cases` reports it as not this tool's part, with that reason. |
| P8.3 | In another repository | Return By and Recall Check | The interruption case concerns Return By's outage and Recall Check's remedy; `python3 -m decisionkit.cases` reports it as not this tool's part. |

## Page 9 · Engineering

| ID | Status | Where built | How checked |
|---|---|---|---|
| P9.1 | Met | `core/kit.py` (Toolkit, Product, Endpoint), `decisionkit/policybook/`, shared `core/`, outbox worker in `server.py`, `core/db.py` | `docs/architecture.md` read against the code; `test_core` passes. |
| P9.2 | Met | `Toolkit.call` gateway, `server.py`, `chat.py`, `sdk.py`, `skills/policybook/scripts/_client.py` | `test_core.Workspaces` and `test_server` pass. |
| P9.3 | Met | `GET /policies` in `decisionkit/policybook/service.py`; the other four interfaces are in their repositories | `test_server` and `test_policybook_service` pass. |
| P9.4 | Met | `core/envelope.py` | `test_core.Envelope` passes. |
| P9.5 | Met | `Toolkit.correct`, `reminders.revoke_for_result`, `on_superseded` handlers | `test_policybook_service` passes. |
| P9.6 | Simulated | `core/db.py` (SQLite for PostgreSQL), `core/blobs.py` (folder for object storage), `core/outbox.py` | `test_core.Jobs` and `test_core.ChatAndSdk` pass. PostgreSQL and a real object store are not used (standard library only). |
| P9.7 | Met | `core/ledger.py` (`record_cost`, `cost_report`); `GET /costs`, `/usage`, `ops costs` | `test_platform_ops.CostsAndMetrics` passes. Unit prices are placeholders for the simulated stand-ins. |

## Page 10 · Quality and evaluation

| ID | Status | Where built | How checked |
|---|---|---|---|
| P10.1 | Simulated | `eval/policybook/`, `evidence/policybook/` (each batch names sample source, dataset version and denominator) | `sh eval/policybook/check.sh` reruns byte for byte (step 2 of `./verify.sh`). Measured on synthetic data with the simulated model: 150 of 150 fictional sources checked, spot check 208 of 208 published slots agree, 10 of 10 changes flagged; real-store coverage 0 of 150. |
| P10.2 | Simulated | Two arms on the same inputs and seeded simulated model | `evidence/policybook/two-way.json`: prompt only 115 vs 0 wrong values published. The prompt-only arm is a simulated error rate, not a real model. |
| P10.3 | Simulated | Rule and dataset versions per batch; truth specs apart from the product code (`eval/policybook/`); pending-evaluation text on the tool's page | `test_policybook_eval` passes. Truth labels are written apart from the product but by the same builder (an independent labeller needs real people). |
| P10.4 | Simulated | Five-stage traces in the tool's comparison evidence; injected faults | `test_policybook_eval` passes. The model is simulated. |

## Page 11 · Business

| ID | Status | Where built | How checked |
|---|---|---|---|
| P11.1 | Simulated | `core/ledger.py` (`PRICE_PLANS`, `meter`, `quota`), `GET /usage`, `site/help.html` | `test_platform_ops.CostsAndMetrics` passes; failures and replays are not billed. No payment is taken. |
| P11.2 | Met | Sample on the home page (Store Policy Book's sample button) and anonymous calls | `test_server` passes; an anonymous call returns the full result with an invitation to save. |
| P11.3 | Simulated | No-key examples: `skills/policybook/`, `python3 -m decisionkit.policybook demo` | `test_policybook_service` passes. Real customer orders and review time need real customers and people. |
| P11.4 | Simulated | `ledger.record_metric`, `metrics_report` at `GET /metrics` and `ops metrics` | `test_policybook_fixes.CoverageAndMetrics` and `test_core.Money` pass. Payments are sandbox only. |
| P11.5 | Simulated | `ledger.contribution`, `contribution_report` at `GET /metrics` | `test_core.Money.test_contribution_formula` passes. Revenue is sandbox only. |

## Page 12 · Delivery route

| ID | Status | Where built | How checked |
|---|---|---|---|
| P12.1 | Not doable here | A: anonymous trial, workspaces, evidence, `/me/delete`, outbox retry, correct and recompute, `samples_only`; B: `decisionkit/policybook/` with its coverage limits; C: `decisionkit/cases.py`; E: `site/help.html`, `/support`, `site/status.html` | `test_platform_ops.SamplesOnlyAndJobs` and `test_server` pass. D (an outside pilot) and E's blind tests need outside people. |
| P12.2 | Met | `decisionkit/drills.py`, `core/lifecycle.py` | `python3 -m decisionkit.drills` runs the drills that apply here: stale source and user exit (concurrent approval is Haggle's); `test_integration.Drills` and `test_platform_ops.RestoreWithTombstones` pass. |
| P12.3 | Met | Delivery pack `docs/policybook/`, `skills/policybook/`, `decisionkit/validate.py`, `README.md` with claim markers | `python3 -m decisionkit validate` returns PASS (19 claims, 4 evidence files, 1 marked doc lines in `docs/policybook/*.md`, 4 markers in `README.md`); `test_integration.Validator` passes. |
| P12.4 | Met | `core/controls.py` (`STOP_CONDITIONS`, `stop`, `resume`), `Toolkit._guard_egress` | `test_core.Controls`, `test_platform_accounts.CrossAccountEgress` and `test_policybook_service` pass. |

## Page 13 · Sources and limits

| ID | Status | Where built | How checked |
|---|---|---|---|
| P13.1 | Simulated | `core/integrations.py` (off by default, consent per request) | `test_platform_ops.Integrations` passes. All are local stand-ins. |
| P13.2 | Simulated | `policybook/engine.to_schema_org`, `core/policy_schema.py` | `test_policybook_fixes.SchemaOrg` passes. |
| P13.3 | Simulated | US-only region and holidays; `site/help.html`; `chat.py`; `decisionkit/agentverse.py` (offline manifest, not registered) | `test_platform_ops.AgentAdapter` and `test_core.ChatAndSdk` pass. Registering on an agent network needs an account. |

## Extras beyond the plan

| Extra | Where |
|---|---|
| Households with owner, member and viewer roles, invite codes, per-result or per-product sharing, shared to-dos | `decisionkit/core/household.py`, `core/accounts.py` (`ROLE_CAN`), `site/household/`, `tests/test_platform_accounts.py` |
| Device trial workspaces kept apart and merged only on a yes | `core/accounts.py`, `POST /session/trial`, `tests/test_platform_accounts.py` |
| Cross-account egress guard as a second check before any row leaves | `core/kit.py:_guard_egress`, `tests/test_platform_accounts.py` (`CrossAccountEgress`) |
| Metrics, usage and cost endpoints | `decisionkit/server.py` (`GET /metrics`, `/usage`, `/costs`), `core/ledger.py` |
| Backup and restore with a tombstone log (restore refuses a home without the log) | `decisionkit/core/lifecycle.py`, `ops backup` / `ops restore`, `tests/test_platform_ops.py` (`RestoreWithTombstones`) |
| Operator commands: status, jobs, retry, costs, metrics, off, on, resume, samples-only mode | `decisionkit/__main__.py` (`_ops`), `docs/runbook.md` |
| Support requests kept per workspace | `decisionkit/server.py` (`/support`), `tests/test_server.py` |
| Signed, retried Policy Book webhooks and a reviewer role | `decisionkit/policybook/service.py`, `tests/test_policybook_fixes.py` (`Webhooks`, `ReviewerRole`) |
| Offline agent manifest and chat-protocol adapter | `decisionkit/agentverse.py`, `GET /agent/manifest`, `POST /agent/chat` |
| Python SDK and structured chat messages on the same gateway | `decisionkit/sdk.py`, `decisionkit/chat.py` |
| Hand-off files between the five repositories, with digest check and a second yes | `decisionkit/core/handoff_file.py`, `GET /links/<id>/export`, `POST /handoffs/import`, `site/dossier/`, `handoffs/`, `tests/test_handoff_file.py` |
