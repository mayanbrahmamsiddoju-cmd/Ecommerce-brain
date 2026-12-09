# Olist commerce field review — `olist-candidate-v1`

Scope: the four files identified by `archive-967e41e04fc3.json`, selected for restricted local non-commercial staging. This is a field-handling plan, not authorization to create canonical records or approve individual entity links. The staged file manifest and batch record retain the source version, checksum, mapping version and source row end line. Source identifiers are pseudonymous and must not be logged or sent to an LLM.

| Source | Source fields and grain | Intended handling / unresolved constraints |
| --- | --- | --- |
| Orders | `order_id` is the observed unique, nonempty order key; `customer_id` is a source reference. | Retain as strings, scoped to this source. Do not construct a customer from the key alone; the customer file is excluded. Canonical customer/order creation awaits a reviewed, privacy-appropriate mapping. |
| Orders | `order_status` | Retain the exact source label. Eight labels were profiled; status normalization and eligible-sales rules require explicit review. Do not infer cancellations from `unavailable`. |
| Orders | `order_purchase_timestamp`, `order_approved_at`, `order_delivered_carrier_date`, `order_delivered_customer_date`, `order_estimated_delivery_date` | Retain original text and nulls. The current staging rules require and parse only purchase time; the other timestamps have not been fully validated. Source timezone semantics are unverified; no conversion to UTC or India time is authorized. |
| Items | (`order_id`, `order_item_id`) is the observed unique composite key; `product_id`, `seller_id` are source references. | Preserve each component and line grain. Cross-file foreign-key integrity and key semantics must be checked before any join; seller data is excluded. Do not infer product identity from names or unrelated datasets. |
| Items | `price`, `freight_value`, `shipping_limit_date` | Retain original text; staged amounts are checked as non-negative finite decimals and shipping time is parsed if present. Amounts are BRL, with freight separate. Never map them into INR columns or treat freight as merchandise GMV. |
| Payments | (`order_id`, `payment_sequential`) is the observed unique composite key; `payment_type`, `payment_installments`, `payment_value` | Preserve source values and BRL. The value is checked as a non-negative finite decimal; type and installment constraints have not been fully validated. Payment value is not automatically order-item GMV. Review order references and multiplicity before joining. |
| Products | `product_id` is the observed unique, nonempty key. | Preserve the source identifier. No product name exists; do not fabricate one or map directly to the current required-name canonical table. |
| Products | `product_category_name`, `product_name_lenght`, `product_description_lenght`, `product_photos_qty`, `product_weight_g`, `product_length_cm`, `product_height_cm`, `product_width_cm` | Retain source values, units and spelling as given, including nulls. Category normalization, numeric constraints and any translation require review; do not force into the existing restricted category enum. |

## Candidate referential-integrity inspection

A read-only, checksum-verified inspection of the four declared source files found:

| Candidate relationship | Parent rows | Child rows | Missing parent keys | Duplicate parent keys | Missing child keys | Unmatched child rows |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Orders `order_id` → items `order_id` | 99,441 | 112,650 | 0 | 0 | 0 | 0 |
| Orders `order_id` → payments `order_id` | 99,441 | 103,886 | 0 | 0 | 0 | 0 |
| Products `product_id` → items `product_id` | 32,951 | 112,650 | 0 | 0 | 0 | 0 |

These counts are evidence about exact key values in this version, not approval of relationship semantics, canonical identity mappings, or publication. Inspect with `uv run --directory backend python -m app.ingestion.olist_relationships --data-root ../data`; no source rows or identifiers are printed. The profiler verifies both source hashes before and after each comparison. Parent uniqueness does not prove child uniqueness; see the separate composite-key profile.

## Publication gates

All cross-file relationships remain candidates until source semantics and referential integrity are verified; a shared-looking key alone is not approval. The current canonical models require INR amounts, mandatory product names and customer emails, and do not carry record-level provenance. They are not compatible with this source. Phase 5 must address the model and migrations, provenance, BRL currency, source time semantics, status and eligibility policies, and identity mapping review before loading any canonical records. Preserve raw/staged artifacts and never silently merge Olist with the fictional Indian business.

The `olist-candidate-v1` label records this plan; it is not evidence that every row has passed all domain validations. Staging rejects only the rules explicitly supplied in `backend/scripts/stage_olist.py`. Historical support, inventory, marketing, regional and view signals are unavailable unless independently sourced and reviewed.
