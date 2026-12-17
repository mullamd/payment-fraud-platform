# Data Contract

The backend (`payment-fraud-platform`) **writes** these records; the portal (`risk-analytics-portal`) and the Fraud Investigation Agent **read** them. The repositories share no code, so this document is the agreement between them.

**Version:** 1.0

## Rules for changing the contract

| Change | Allowed? | How |
|---|---|---|
| Add an optional field | Yes, non-breaking | Update this document, then the backend; readers ignore unknown fields |
| Rename or remove a field, change a type or meaning | Breaking | Bump the major version, update this document first, ship readers that accept both versions, then switch the writer |

Every record carries `schema_version` so readers can tell versions apart.

## Conventions

- Timestamps: ISO 8601 in UTC, e.g. `2026-10-26T14:32:07Z`.
- Money: `amount` as a decimal number with a separate ISO 4217 `currency` code.
- Countries: ISO 3166-1 alpha-2 codes (`US`, `RO`).
- Identifiers are opaque strings. All values are synthetic.
- Text fields that originate from payments (for example `merchant`) are **untrusted input**: readers must display them as text and never interpret them as instructions or markup.

## 1. Payment event (Kafka `payments.raw`)

Produced by the simulator; key = `card_id`.

| Field | Type | Example | Notes |
|---|---|---|---|
| `schema_version` | string | `"1.0"` | |
| `payment_id` | string | `"p-7f3a9c"` | Unique |
| `card_id` | string | `"card-1042"` | Kafka key |
| `customer_id` | string | `"cust-1042"` | |
| `amount` | number | `1899.00` | |
| `currency` | string | `"USD"` | |
| `merchant` | string | `"QuickElectronics"` | Untrusted text |
| `merchant_category` | string | `"electronics"` | |
| `country` | string | `"RO"` | |
| `device_id` | string | `"dev-9x81"` | |
| `channel` | string | `"online"` | `online` or `in_store` |
| `timestamp` | string | `"2026-10-26T14:32:07Z"` | |

## 2. Decision (DynamoDB `decisions`, S3/Athena `decisions`, Kafka `payments.decisions`)

Written by the Scoring Lambda for every payment. DynamoDB keys: partition `payment_id`; a global secondary index on `card_id` + `decided_at` supports per-card lookups.

| Field | Type | Example | Notes |
|---|---|---|---|
| `schema_version` | string | `"1.0"` | |
| all payment event fields | | | Copied from the event |
| `decision` | string | `"BLOCK"` | `APPROVE`, `REVIEW` or `BLOCK` |
| `risk_score` | number | `0.96` | 0.0 to 1.0 |
| `model_score` | number or null | `0.94` | XGBoost fraud probability; `null` while `model_version` is `"none"` (rules-only MVP) |
| `rules_fired` | list of objects | `[{"rule": "amount_spike", "detail": "30x average", "weight": 0.55}]` | Empty list if none; `weight` is that rule's share of the risk score |
| `model_version` | string | `"xgb-2026-10-20"` | `"none"` until the ML model is added |
| `rules_version` | string | `"1.0"` | |
| `decided_at` | string | `"2026-10-26T14:32:07.084Z"` | |
| `latency_ms` | number | `84` | Kafka timestamp to decision |
| `investigation_status` | string | `"PENDING"` | `NOT_REQUIRED` for `APPROVE`; otherwise `PENDING`, `COMPLETED`, `SKIPPED_CAP` or `FAILED` |
| `investigation` | object | see section 4 | DynamoDB only (not in S3 or Kafka); added by the investigation agent |

S3 layout: `s3://<data-lake>/decisions/dt=YYYY-MM-DD/<batch-id>.json`, partitioned by date for Athena. `dt` is the date of `decided_at` (UTC). Each file holds one Lambda batch as JSON lines: one decision per line, with exactly the fields above except `investigation`, which are the columns of the Glue table `decisions` (a unit test checks this). `<batch-id>` is a hash of the batch's Kafka positions, so a retried batch overwrites its own file instead of adding a duplicate; in DynamoDB a retry overwrites the item with the same `payment_id`.

DynamoDB stores numbers as Number (`Decimal` in Python) and a missing `model_score` or `latency_ms` as NULL.

## 3. Customer profile (DynamoDB `profiles`)

Written by the Scoring Lambda; partition key `card_id`.

| Field | Type | Example |
|---|---|---|
| `schema_version` | string | `"1.0"` |
| `card_id` | string | `"card-1042"` |
| `home_country` | string | `"US"` |
| `avg_amount` | number | `62.40` |
| `known_devices` | list of strings | `["dev-a1", "dev-b7"]` |
| `last_country` | string | `"US"` |
| `last_payment_at` | string | `"2026-10-26T14:28:51Z"` |
| `recent_payment_times` | list of strings | last 10 timestamps |
| `payment_count` | number | `14` (approved payments the profile has learned from) |
| `recent_decisions` | list of maps | last 20 decisions for this card (see below) |

Only `APPROVE` payments update `avg_amount`, `known_devices`, `last_country`, `last_payment_at` and `payment_count`; every payment adds to `recent_payment_times`. A field with no value yet (for example `last_country` for a card that has had no approved payment) is left out of the item.

`recent_decisions` lets the Scoring Lambda handle a redelivered Kafka batch safely: a payment whose `payment_id` is already in the list gets the same decision again, and the profile is not changed, so no payment is counted twice. Each entry holds `payment_id`, `decision`, `risk_score`, `rules_fired`, `rules_version`, `decided_at` and `latency_ms`, with the same meaning as in the decision (section 2). Profiles saved before this field existed have no `recent_decisions` and start with an empty list. It is for the Scoring Lambda only: readers should use the `decisions` table.

## 4. Investigation (DynamoDB `decisions`, field `investigation`)

Written by the Fraud Investigation Agent on the payment's own decision item, so the portal can read it without another table or permission. `investigation_status` becomes `COMPLETED` (with a report) or `FAILED` (with `error` instead of the report fields). The agent changes these two fields only, and never replaces a finished report. A payment scored a second time is written again as a whole, which removes its report.

| Field | Type | Example | Notes |
|---|---|---|---|
| `schema_version` | string | `"1.0"` | |
| `verdict` | string | `"LIKELY_FRAUD"` | `LIKELY_FRAUD`, `LIKELY_LEGIT` or `NEEDS_MORE_INFO` |
| `confidence` | string | `"high"` | `low`, `medium` or `high` |
| `summary` | string | `"Purchase from Romania 4 minutes after a US purchase..."` | Plain-language explanation |
| `evidence` | list of objects | `[{"finding": "device never used on this card", "source": "get_customer_profile"}]` | 1 to 8 findings; `source` is `get_case`, `get_customer_profile` (as it was at the time of the payment), `get_recent_activity` (before it) or `get_later_activity` (the 24 hours after it), and must be a tool that was really called (checked in code) |
| `recommended_actions` | list of strings | `["keep card blocked", "contact customer"]` | Recommendations only; the agent takes no action |
| `tools_used` | list of objects | `[{"tool": "get_customer_profile", "at": "..."}]` | Audit trail |
| `model_id` | string | Bedrock model identifier | |
| `input_tokens`, `output_tokens` | number | `18450`, `1720` | Cost tracking |
| `started_at`, `completed_at` | string | timestamps | |
| `error` | string | `"turn limit reached without a report"` | Only when the status is `FAILED` |
| `analyst_decision` (planned) | string | `"CONFIRMED_FRAUD"` | Written by the portal: `CONFIRMED_FRAUD`, `FALSE_POSITIVE` or empty until reviewed |
| `analyst_id` (planned) | string | `"analyst-01"` | Written by the portal |
| `analyst_notes` (planned) | string | free text | Written by the portal; untrusted text |
| `reviewed_at` (planned) | string | timestamp | Written by the portal |

Planned: the portal may write **only** the `analyst_*` and `reviewed_at` fields. Everything else is owned by the agent.
