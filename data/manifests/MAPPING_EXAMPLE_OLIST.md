# Olist mapping candidates — not approved

The Olist dataset is a Brazilian historical source. The four prepared commerce files have a restricted non-commercial staging selection documented in `olist_commerce/SOURCE_REVIEW.md`. These are **candidate relationships**, not approved canonical mappings. This document does not register or load a source version.

## Inspection of downloaded archive

A read-only inspection of the Kaggle download found nine CSV files. Archive SHA-256: `967e41e04fc306fe604e2a693f488995a8b41e5047418f8a5c8e4abd6deca784`. The archive is not committed; only four extracted files are selected for restricted staging.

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

## Profiled staging fields and mapping constraints

The application profiler verified the four locally prepared files against their manifest. It observed the following fields and candidate keys; these are staging observations, not authorization to publish:

| Source file | Observed fields | Candidate key | Proposed canonical interpretation / constraints |
| --- | --- | --- | --- |
| Orders | `order_id`, `customer_id`, `order_status`, `order_purchase_timestamp`, `order_approved_at`, `order_delivered_carrier_date`, `order_delivered_customer_date`, `order_estimated_delivery_date` | `order_id` | Source order identity and status; retain the source customer key. Timestamps are naive and cannot be stored as UTC instants until source timezone semantics are established. |
| Order items | `order_id`, `order_item_id`, `product_id`, `seller_id`, `shipping_limit_date`, `price`, `freight_value` | (`order_id`, `order_item_id`) | Source order-item identity; price and freight are separate BRL amounts. Validate joins and monetary rules before mapping. |
| Payments | `order_id`, `payment_sequential`, `payment_type`, `payment_installments`, `payment_value` | (`order_id`, `payment_sequential`) | Source payment identity and BRL payment value. Payment amount is not automatically merchandise GMV. |
| Products | `product_id`, `product_category_name`, `product_name_lenght`, `product_description_lenght`, `product_photos_qty`, `product_weight_g`, `product_length_cm`, `product_height_cm`, `product_width_cm` | `product_id` | Product identity and optional source attributes; no product name exists. Units are explicit in the column names; preserve missing values. |

All four candidate keys had zero missing and duplicate values in the inspected version. This does not establish referential integrity or prove the meaning of a key. Run `uv run --directory backend python -m app.ingestion.olist_profile --data-root <absolute-data-directory>` to reproduce aggregate profiles; profiling does not approve a source.

| Candidate source identity | Candidate mapping | Review needed |
| --- | --- | --- |
| Product `product_id` | Product identity | Verify column and uniqueness against the actual file. Do not invent missing product names. |
| Order `order_id` | Order identity | Verify actual schema, status semantics and timestamp timezone. |
| Order item `(order_id, order_item_id)` | Order item identity | Verify composite-key uniqueness and documented order/product relationships. |
| Customer `customer_id` and `customer_unique_id` | Customer and order relationship | Inspect the actual customer table and documented key semantics; do not treat different identifiers as interchangeable. |

Historical amounts must remain **BRL** with an explicit currency and historical provenance. Never copy BRL amounts into `total_amount_inr` or `price_inr`. Do not fabricate customer email addresses or pretend that Brazilian customers are the fictional Indian business's real customers. The current canonical schema does not meet these requirements and **must not be used for Olist publication** without a compliant migration and reviewed mappings.

The selected raw files must remain unchanged and are recorded with per-file checksums. The selection is limited to restricted staging; identity mappings still require documented evidence and administrative review. Canonical transformation and loading are Phase 5 work and are not implemented by this document.
