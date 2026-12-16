# Store Policy Book versions

## Rule and data versions

| Item | Version | Where |
|---|---|---|
| Pipeline rules (reader patterns, quote checks, publish rules) | `policybook-rules-2026.12.1` | `decisionkit/policybook/pipeline.py` `RULE_VERSION` |
| Fictional dataset | `policybook-fictional-150-v1` (generator seed 20261213) | `eval/policybook/gen.py` |
| Catalog build | `decisionkit/policybook/data/catalog.json`, built by `python3 -m decisionkit.policybook build` | |
| Record schema | shared `decisionkit/core/policy_schema.py`; optional keys added: `effective_quote`, `page_last_updated`, `site_terms`, `previous_version`, `review_notes`, `rule_version`, `category`, `legal_entity`, `official_domain` | |

Every Result carries `rule_version`; every record carries the `rule_version` it was built with, its `version`
(effective date) and its `snapshot_digest`.

## How policy versions work

- A version is named by its effective date. One store can have several channel scopes (for example
  `online:first_party` and `online:third_party`), each with its own chain of versions.
- Publishing a new version closes the previous one: its `effective_to` becomes the day before the new `effective_from`.
  Old versions stay queryable: `GET /policies?merchant=...&date=<old date>` answers from the version in force then.
- A page whose text changed but whose fields did not change publishes no new version
  (`rechecked_no_field_change`).
- A page without an effective date stays a `pending-...` draft; the reviewer cannot publish it until an effective date
  is found on the page or in an announcement.
- The warranty table follows page versions: a new published version (or changed warranty terms) adds a warranty row
  with that version and sets `effective_to` on the previous row.
- A wrong published version can be withdrawn (`POST /policies/review` with `decision: withdraw` and a reason). It stays
  in the history as `withdrawn`, the previous version applies again, and subscribers receive a to-do
  (`policy.withdrawn` event).

## Version changes in the fictional catalog

`eval/policybook/gen.py` writes 12 re-fetched pages (`decisionkit/policybook/data/changes.json`): 10 with a field change
and 2 with wording changes only. The build ingests them; the results are in `catalog.json` under `changes` and in
`evidence/policybook/spot-check.json` under `changes`.

| Change | Store | From -> to | Changed fields | Decision |
|---|---|---|---|---|
| chg-01 | wren-crest-emporium | 2026-03-02 -> 2026-12-03 | return_window | published |
| chg-02 | yarrow-grove-furnishings | 2026-04-23 -> 2026-12-04 | price_adjustment | published |
| chg-03 | maple-brook-tech | 2026-03-15 -> 2026-12-05 | holiday_extension | published |
| chg-04 | pebble-bridge-sports | 2026-04-26 -> 2026-12-06 | return_fees | published |
| chg-05 | orchard-trail-exchange | 2026-09-27 -> 2026-12-07 | membership_extension | published |
| chg-06 | moss-mill-market | 2026-05-31 -> 2026-12-08 | non_returnable | published |
| chg-07 | iris-spring-pantry | 2026-03-04 -> 2026-12-09 | refund_method | published |
| chg-08 | indigo-hearth-apothecary | 2026-06-27 -> 2026-12-10 | category_exceptions | published |
| chg-09 | umber-hill-sports | 2026-08-05 -> 2026-12-11 | return_window, category_exceptions | published |
| chg-10 | kelp-lane-market | 2026-04-22 -> 2026-12-12 | price_adjustment | published |
| chg-11 | tidal-peak-furnishings | 2026-09-05 | none (wording only) | no new version |
| chg-12 | garnet-grove-electronics | 2026-02-27 | none (wording only) | no new version |

## Change log

- `policybook-rules-2026.12.1`: first release of the pipeline, catalog, interface, page, Skill and evaluation.
