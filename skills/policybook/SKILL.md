---
name: store-policy-book
description: Look up a US store's return and price-adjustment policy for a given date, purchase channel (online or in store) and seller (the store itself or an independent marketplace seller), with the exact sentence each value was read from, the page, the fetch time, the dates the version applies to and the reviewer. Use when someone asks how long they have to return something, whether a store refunds a price drop, what a holiday or membership extension allows, which items cannot be returned, or what changed between two versions of a policy. The catalog in this build holds fictional stores only; real-store coverage is 0 of 150.
---

# Store Policy Book

The Store Policy Book keeps versioned return and price-adjustment policies. Each record
has 8 field groups, and every field has one of six statuses:

| status | text to relay | what it means |
|---|---|---|
| `stated` | Stated by the policy | the value comes with at least one exact quote from the page |
| `not_stated` | Not stated on the page | the page is silent; this is **not** "not offered" |
| `explicitly_not_offered` | Explicitly not offered | the page says the store does not offer it |
| `conflicting` | Conflicting passages | two passages disagree; both are kept and no value is chosen |
| `inaccessible` | Page could not be read | 404, timeout, sign-in wall or automated access not permitted; this is **not** "no" |
| `pending_review` | Waiting for review | not used for any conclusion |

The 8 groups: 01 return window, 02 category exceptions, 03 holiday extension,
04 membership extension, 05 non-returnable items, 06 price adjustment, 07 refund method,
08 return fees. Warranty is a separate table (`GET /policies/warranty`), never merged into
the return fields.

## Rules you must keep when you relay a result

- Quote the policy sentence (`fields[].quotes[].quote`) for any value you state; do not
  paraphrase a rule as if it were the store's words.
- Say which version you used and the dates it applies to (`record_version`,
  `effective_from`, `effective_to`). Old versions stay queryable: pass the purchase date.
- Never turn `not_stated` or `inaccessible` into "the store does not allow it".
- The fetch date is never the effective date. A page without an effective date stays
  `pending_review` and the lookup answers `to_confirm`.
- For an item sold by an independent marketplace seller, the window and its start event
  come from the seller's own terms: ask for the seller's order note and use
  `seller_note.py`; show it next to the platform's general rule.
- Category exceptions can exclude items (`exclusions`, for example "excluding gaming consoles"): do not
  apply the shorter window to an excluded item. A non-returnable label covers the `categories` it lists;
  `condition: "opened"` means only opened items are excluded.
- When the page does not say whether the purchase or delivery day counts, the earlier deadline is the
  safe one to give (45 days from December 6 -> January 19); say it is the conservative reading.
- When the status is `stale`, the snapshot is older than its maximum age: the fields are
  historical evidence only and no automatic conclusion may be drawn from them.
- Say that the stores in this build are fictional and that fetches and the model are
  simulated (`simulated`, `coverage_note`).

## Scripts (in-process, no keys, structured JSON on stdout)

| script | purpose |
|---|---|
| `scripts/lookup.py MERCHANT [--date D] [--channel online/store] [--seller first_party/third_party]` | the policy in force, 8 groups with quotes and character ranges |
| `scripts/versions.py MERCHANT [--diff] [--from V --to V]` | version history, or the field-level change between two versions |
| `scripts/affected.py MERCHANT PREV NEW orders.json` | for each order, whether the change affects it and why |
| `scripts/seller_note.py MERCHANT "NOTE" [--date D] [--order-ref R]` | apply a seller's order-specific note (seller claim) |
| `scripts/export.py --format json/csv/jsonld [--merchant M] [--out F]` / `--coverage` | downloads, schema.org JSON-LD, coverage and gaps |
| `scripts/validate.py FILE` | refuse records with values without evidence, values that do not match their quotes, an effective date that does not match its quote, fetch date as effective date, merged warranty, or no records (exit 1); exports without page text are checked against the stored snapshot |

Over HTTP the main call is `GET /api/policies?merchant=...&date=...&channel=...&seller=...`
with headers `Authorization: Bearer <token>` (an anonymous token from `POST /api/session/anonymous`
is enough) and `X-Purpose: look_up_policy`. `python3 -m decisionkit.policybook sandbox` prints
curl lines that run as written. Publishing a version (`POST /api/policies/review`) needs an
account with the reviewer role; do not try to publish on someone's behalf.

## Example

```console
$ python3 skills/policybook/scripts/lookup.py harbor-and-pine --date 2026-12-05
{"merchant_id": "harbor-and-pine", "status": "ok", "record_version": "2026-11-15",
 "fields": [{"group": "return_window", "status": "stated", "summary": "30 days from delivery; ...",
             "quotes": [{"quote": "...", "char_range": [..]}]}, ...],
 "envelope": {"result_id": "res_...", "rule_version": "policybook-rules-2026.12.1", ...}}
```
