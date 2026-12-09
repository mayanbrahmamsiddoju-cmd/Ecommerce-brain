# Olist mapping candidates — not approved

The Olist dataset is a Brazilian historical source. These are **candidate relationships**, not approved mappings; actual files, rights, privacy and source dictionary must be inspected before use. No Olist source version is registered or loaded by this document.

Kaggle source: https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce. Its public metadata identifies the license as CC BY-NC-SA 4.0 and describes anonymized real commerce data from 2016–2018. Confirm the license terms and suitability for the intended use, and inspect review text for personal data before selection.

| Candidate source identity | Candidate mapping | Review needed |
| --- | --- | --- |
| Product `product_id` | Product identity | Verify column and uniqueness against the actual file. Do not invent missing product names. |
| Order `order_id` | Order identity | Verify actual schema, status semantics and timestamp timezone. |
| Order item `(order_id, order_item_id)` | Order item identity | Verify composite-key uniqueness and documented order/product relationships. |
| Customer `customer_id` and `customer_unique_id` | Customer and order relationship | Inspect the actual customer table and documented key semantics; do not treat different identifiers as interchangeable. |

Historical amounts must remain **BRL** with an explicit currency and historical provenance. Never copy BRL amounts into `total_amount_inr` or `price_inr`. Do not fabricate customer email addresses or pretend that Brazilian customers are the fictional Indian business's real customers. The current canonical schema does not meet these requirements and **must not be used for Olist publication** without a compliant migration and reviewed mappings.

Raw files, once obtained under suitable terms, must remain unchanged and be recorded with per-file checksums. Dataset selection requires a reviewed source manifest, licensing and privacy review; identity mappings require documented evidence. Canonical transformation and loading are Phase 5 work and are not implemented by this document.
