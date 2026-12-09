# Olist mapping candidates — not approved

The Olist dataset is a Brazilian historical source. These are **candidate relationships**, not approved mappings; rights, privacy and the source dictionary must be reviewed before use. No Olist source version is registered or loaded by this document.

## Inspection of downloaded archive

A read-only inspection of the Kaggle download found nine CSV files. Archive SHA-256: `967e41e04fc306fe604e2a693f488995a8b41e5047418f8a5c8e4abd6deca784`. The archive was downloaded for inspection only and is not committed or selected for use.

| File | Rows | Observed candidate key / issues |
| --- | ---: | --- |
| customers | 99,441 | `customer_id`: no duplicates; includes city and postal prefix; no email |
| orders | 99,441 | `order_id`: no duplicates; some approval and delivery timestamps are missing |
| order items | 112,650 | `(order_id, order_item_id)`: no duplicates; prices and freight are source amounts |
| payments | 103,886 | `(order_id, payment_sequential)`: no duplicates |
| reviews | 99,224 | `review_id` has 814 duplicate occurrences; comments are often missing and may contain personal data |
| products | 32,951 | `product_id`: no duplicates; no product-name column; 610 category values missing |
| sellers | 3,095 | `seller_id`: no duplicates |
| geolocation | 1,000,163 | Postal prefixes are not assumed unique; no identity join approved |
| category translation | 71 | Mapping requires source-specific review |

These are observations, not proof of primary/foreign-key semantics. The standard staging row limit of 1,000,000 also excludes the entire geolocation file without a reviewed bounded adjustment.

The checksum-verified orders CSV was also profiled by the application: 99,441 rows, zero missing or duplicate `order_id` values, and purchase timestamps spanning source calendar dates **2016-09-04 through 2018-10-17**, with zero invalid nonempty values. Header fingerprint: `0465189e63781c13c92d37ae90ec9354a57c3e5338b338660fc20f6b8285d3ce`. These are dates as written in the file, not UTC coverage: the source timestamps are naive and their timezone requires review before conversion.

Observed order status counts: `delivered` 96,478; `shipped` 1,107; `canceled` 625; `unavailable` 609; `invoiced` 314; `processing` 301; `created` 5; `approved` 2. These are source labels, not approved canonical status mappings. In particular, do not silently map `unavailable` or `invoiced` to an unrelated canonical state.

Kaggle source: https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce. Its public metadata identifies the license as CC BY-NC-SA 4.0 and describes anonymized real commerce data from 2016–2018. The project owner confirmed non-commercial use; attribution and applicable share-alike terms still apply. Assess the relevant source terms and privacy controls before selection or distribution; free-text reviews remain excluded pending review.

| Candidate source identity | Candidate mapping | Review needed |
| --- | --- | --- |
| Product `product_id` | Product identity | Verify column and uniqueness against the actual file. Do not invent missing product names. |
| Order `order_id` | Order identity | Verify actual schema, status semantics and timestamp timezone. |
| Order item `(order_id, order_item_id)` | Order item identity | Verify composite-key uniqueness and documented order/product relationships. |
| Customer `customer_id` and `customer_unique_id` | Customer and order relationship | Inspect the actual customer table and documented key semantics; do not treat different identifiers as interchangeable. |

Historical amounts must remain **BRL** with an explicit currency and historical provenance. Never copy BRL amounts into `total_amount_inr` or `price_inr`. Do not fabricate customer email addresses or pretend that Brazilian customers are the fictional Indian business's real customers. The current canonical schema does not meet these requirements and **must not be used for Olist publication** without a compliant migration and reviewed mappings.

Raw files, once obtained under suitable terms, must remain unchanged and be recorded with per-file checksums. Dataset selection requires a reviewed source manifest, licensing and privacy review; identity mappings require documented evidence. Canonical transformation and loading are Phase 5 work and are not implemented by this document.
