# Store Policy Book runbook

## Daily operation (fictional build)

| Task | Command |
|---|---|
| Rebuild the catalog after changing snapshots or rules | `python3 -m decisionkit.policybook build` |
| Regenerate the fictional data (deterministic) | `python3 eval/policybook/gen.py` |
| Evaluate and regenerate evidence, claims and the test report | `python3 eval/policybook/run.py` (exit 1 if a measurable target is not met) |
| Check stored numbers against a fresh run | `python3 eval/policybook/run.py --verify` (exit 1 on any mismatch, empty batch or stale report) |
| Everything, including tests | `sh eval/policybook/check.sh` |
| Validate a record file before loading it | `python3 -m decisionkit.policybook validate FILE` (records without `snapshot_text` are checked against the stored snapshot with the same digest) |
| Give or take back the reviewer role | `python3 -m decisionkit.policybook grant-reviewer HANDLE` / `revoke-reviewer HANDLE` (uses the toolkit at `DK_HOME`; the account must have signed in once; audited) |

## Bringing in a changed page

1. A signed-in reviewer posts the page: `POST /api/policies/ingest {merchant, snapshot_text, fetched_at}` (purpose
   `ingest_policy_snapshot`). A page that could not be fetched is posted with `fetch_status` 404 or `timeout` and is
   recorded as inaccessible.
2. The answer lists the draft version, its field diff against the version in force and every check reason. Nothing is
   public yet; lookups keep answering from the old version.
3. An account with the reviewer role publishes or rejects: `POST /api/policies/review {merchant, version, decision}`.
   Any other account gets 403. The reviewer is recorded from the session; a `reviewer` name in the request is ignored.
   Publishing requires an effective date from the page or an announcement. It writes the `policy.published` event in the same
   transaction and an audit row.
4. Processing the queue (`kit.run_queue()` in core) turns the event into a to-do for each subscriber and a webhook
   delivery job for each subscriber with a webhook URL (the next queue run sends it); Return By can re-evaluate affected
   orders from the same event. Webhook attempts are listed by `GET /api/policies/webhook-deliveries`. The shared server in this build does not run the queue on its own
   (no background worker), so an operator or a scheduled job calls `run_queue()`; this is listed as a core change request.

## Rolling back a wrong version

`POST /api/policies/review {merchant, version, decision: "withdraw", reason}` (reviewer role). The version stays in the
history as `withdrawn`, the previous version applies again, subscribers get a to-do and the audit log records it.

## Switching things off

| What | How | Effect |
|---|---|---|
| One store's data | `controls.switch_off(db, "source:policybook:<merchant_id>", reason)` | lookups for that store answer `paused` with the reason; no fields shown |
| All policy data | `controls.switch_off(db, "source:policybook", reason)` | every lookup answers `paused` |
| The whole product | `controls.switch_off(db, "capability:policybook", reason)` | the gateway refuses calls |
| Back on | `controls.switch_on(db, target)` | |

## Stale source drill (plan p.12)

Each store's snapshot is registered as source `policybook:<merchant_id>` with a maximum age of 30 days. When it is older:

- lookups answer `stale`: fields and quotes are shown as historical evidence only and `automatic_conclusions` says
  they are frozen;
- `controls.freeze_stale` freezes every stored result (of any product) that listed the source and returns the list.

Drill: `python3 -m decisionkit.policybook drill-stale cobalt-outfitters` (moves the clock past the maximum age, shows the
frozen results and that history is kept). Fix: re-fetch and ingest the page, then publish.

## Incidents

| Symptom | First check |
|---|---|
| A lookup answers `incomplete` for a store that should work | `GET /api/policies/coverage`: is the store in `gaps` as inaccessible? |
| A lookup answers `to_confirm` with `effective_from` missing | the newest version is a draft without an effective date; find the date and re-ingest |
| `validate` refuses a record | read `problems`: value without evidence, quote not at its range, fetch date as effective date, warranty merged |
| `run.py --verify` fails | the evidence files or claims no longer match a fresh run (spot check, two-way comparison and injections are recomputed): rerun `run.py`, then read `test-report.md` |
| A webhook delivery is `failed` | the subscriber has a to-do; check the URL answers 2xx and verify the signature with the secret given at subscribe time |
| Publishing answers 403 | the account lacks the reviewer role: `grant-reviewer HANDLE` |
