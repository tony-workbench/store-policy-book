# Store Policy Book data dictionary

The record format is the shared schema in `decisionkit/core/policy_schema.py` (also used by Return By). The Policy Book
adds optional keys only; it does not change required ones.

## Record (one version of one store's policy for one channel scope)

| Key | Type | Meaning |
|---|---|---|
| `merchant_id` | string | kebab-case id, unique after de-duplication |
| `merchant_name` | string | display name (fictional) |
| `region` | string | `US` |
| `channel_scope` | list | `online`, `store`, or `online:first_party` / `online:third_party` (and `store:...`) for marketplaces |
| `version` | string | the effective date (`YYYY-MM-DD`); drafts without one use `pending-<fetch date>-<digest8>` |
| `effective_from` | date or null | stated by the page or an announcement; never the fetch date |
| `effective_to` | date or null | the day before the next published version takes effect |
| `effective_from_basis` | `page_text` / `announcement` / `unknown` | where the effective date came from; `unknown` cannot be published |
| `effective_quote` | evidence or null | the sentence that states the effective date (optional key) |
| `page_last_updated` | date | a "last updated" line, kept as a note and never used as the effective date (optional) |
| `fetched_at` | ISO time | when the snapshot was fetched (simulated fetch time) |
| `snapshot_digest` | `sha256:...` | digest of the snapshot text |
| `snapshot_text` | string | the snapshot (exports leave it out unless `with_snapshot=true`) |
| `source_url` | URL | the official policy page (`.example` domain) |
| `site_terms` | `quote_with_link` / `not_permitted` / `unknown` | permitted use read from the site terms (optional) |
| `permitted_use` | string | how the record may be used: `fictional_demo` here |
| `review_status` | `pending_review` / `published` / `rejected` / `withdrawn` / `rechecked_no_field_change` / `superseded_draft` | |
| `reviewer` | string | who published it; `sim-reviewer (automated rule checks only; no human reviewer in this build)` for the fictional catalog; for a version published at run time, the signed-in account with the reviewer role (`handle (account id)`) |
| `previous_version` | string | the version this one replaced (optional) |
| `review_notes` | list | why a record is pending, or other review remarks (optional) |
| `rule_version` | string | pipeline rule version, `policybook-rules-2026.12.1` |
| `fields` | object | the 8 field groups below; warranty is never one of them |

## Field (each of the 8 groups)

| Key | Meaning |
|---|---|
| `status` | `stated`, `not_stated`, `explicitly_not_offered`, `inaccessible`, `conflicting`, `pending_review` |
| `value` | only when `status` is `stated`; shape per group below |
| `evidence` | list of evidence: `quote` (verbatim), `text_range` [start, end) in `snapshot_text`, `source`, `version`, `fetched_at`, `kind` `policy_snapshot`, `permitted_use`, `locator` {url, field, section} |
| `readings` | for `conflicting`: both readings, no value chosen |
| `review_reasons` | for `pending_review`: why the field was not accepted |

Status text shown everywhere (never color alone): stated "Stated by the policy"; not_stated "Not stated on the page";
explicitly_not_offered "Explicitly not offered"; inaccessible "Page could not be read (not the same as 'no')";
conflicting "Conflicting passages: both kept, no value chosen"; pending_review "Waiting for review: not used for any
conclusion".

## Values by group

| Group | Value shape |
|---|---|
| 01 `return_window` | `{days, start_event: purchase/delivery/pickup, first_day_counts: true/false/null, day_type: calendar/business/null, final_action: request/ship/deliver/null}` |
| 02 `category_exceptions` | list of `{category, days, start_event, opened, condition, seller: third_party/null, channel, rule: seller_terms/return_in_store/null, exclusions: [items the exception does not cover], final_action: ship/null}`; every entry has `exclusions` (empty list when none is stated) and `final_action` (`ship` when the page says the items "must be shipped back within" the days, `null` when it only says "returned") |
| 03 `holiday_extension` | `{purchase_from: MM-DD, purchase_to: MM-DD, fixed_deadline: MM-DD, combine: later_of/replace/not_stated}`; ranges may cross the year end |
| 04 `membership_extension` | list of `{tier, extra_days, total_days, eligibility_from, stacks: true/false/null}` |
| 05 `non_returnable` | list of `{label, categories: [item categories the label covers], condition: opened/null, exceptions}`; `categories` lists what the page names ("Final sale items include swimwear and earrings.") and otherwise the categories the label itself names (for example `custom-embroidered` -> `["custom"]`); `condition: "opened"` means the items are excluded only once opened |
| 06 `price_adjustment` | `{window_days, compared_against, proof, max_claims}` |
| 07 `refund_method` | `{methods: [original_payment, store_credit, gift_card], processing: {days, day_type, from_event}}` |
| 08 `return_fees` | `{mail_shipping: free/fee/null, mail_fee: {minor, currency}, store: free/..., restocking: [{category, percent}]}` |

`null` inside a value means the page does not say; it is never filled with a default.

## Warranty table (separate, not in the 1,200 field slots)

`{merchant_id, version, status, value: {responsible, store_days}, evidence, source_url, fetched_at, review_reasons, effective_to, previous_version}`.
A store's row gets a new version when its page changes (a new published policy version, or changed warranty terms); the
previous row keeps `effective_to`. A store whose page could not be read has one row with `status: "inaccessible"`,
`version: null` and the reason in `review_reasons`.
`responsible`: `manufacturer` (claims go to the manufacturer), `store_then_manufacturer` (the store handles a stated
period, then the manufacturer), `manufacturer_only_store_declines` (the store handles no warranty claims).

## Target list row (`targets` in `data/catalog.json`)

`merchant_id, name, category, legal_entity, official_domain, aliases, source_url, rejected_urls, site_terms,
fetch_status, fetched_at, outcome (extracted/inaccessible), reason, record_state (published/pending_review/inaccessible),
versions`.

## CSV export

One row per record and field group: `merchant_id, merchant_name, region, channel_scope, version, effective_from,
effective_to, effective_from_basis, review_status, reviewer, field, status, summary, value_json, quotes, text_ranges,
source_url, fetched_at, snapshot_digest, permitted_use`. Multiple quotes are joined with ` | `.

## schema.org mapping (`MerchantReturnPolicy`)

| Policy Book | schema.org |
|---|---|
| `return_window.days` | `merchantReturnDays` with `returnPolicyCategory` `MerchantReturnFiniteReturnWindow` |
| `channel_scope` online / store | `returnMethod` `ReturnByMail` / `ReturnInStore` |
| `holiday_extension` | `returnPolicySeasonalOverride`: a list of `MerchantReturnPolicySeasonalOverride` (`startDate`, `endDate`, the fixed deadline as a date in `merchantReturnDays`), one per year whose season overlaps the version's effective dates; an open-ended version lists its effective year and the next two, and `ext:holiday_extension.recurs` says the same dates repeat yearly |
| `non_returnable` | `x-policybook-category-policies`: one complete `MerchantReturnPolicy` per category with `returnPolicyCategory` `MerchantReturnNotPermitted`, to be linked from that category's offers (`Offer.hasMerchantReturnPolicy`); the category, label, condition and exceptions are `ext:` properties |
| `category_exceptions` | `x-policybook-category-policies`: one `MerchantReturnPolicy` per category with `MerchantReturnFiniteReturnWindow` and `merchantReturnDays`; start event, opened condition, seller, channel, rule, exclusions and final action are `ext:` properties (schema.org has no terms for them) |
| `refund_method.methods` | `refundType` `FullRefund` / `StoreCreditRefund` |
| `return_fees` free / fee | `returnFees` `FreeReturn` / `ReturnShippingFees` with `returnShippingFeesAmount` |
| `return_fees.restocking` | `restockingFee` (percent) |
| `region` | `applicableCountry` |

schema.org scopes a return policy to items only by linking it from their offers, so a single `MerchantReturnPolicy`
cannot say "not returnable for swimwear"; the per-category nodes are meant to be attached that way. Everything else is
an extension property (`additionalProperty`, name `ext:...`): start event, first-day rule, day type, final action, the
category exception and non-returnable values as JSON, membership, price adjustment, refund processing, in-store fees,
each field's status, version, effective dates, reviewer, snapshot digest, evidence quotes. The export includes an
`x-policybook-mapping` table (`engine.SCHEMA_ORG_MAPPING`) listing which fields map and which are extensions.
