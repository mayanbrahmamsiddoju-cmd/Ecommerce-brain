# Phase 4 Ingestion — Mapping Example

This document demonstrates a **documented mapping decision** from a hypothetical Brazilian Olist-like historical dataset to the fictional Indian canonical business schema. No dataset is included; this is a **design artifact only**.

---

## Context

- **Source:** Olist-like Brazilian e-commerce historical data (BRL, Portuguese labels)
- **Target:** Fictional Indian operation (INR, Asia/Kolkata business timezone)
- **Dataset origin:** `HISTORICAL`
- **Geography:** Brazil
- **Currency:** BRL
- **Status:** Approved for research and design; **not for production inference**

---

## Entity Mapping Decisions

### 1. Products

| Source Entity | Source Primary Key | Canonical Entity | Canonical ID | Mapping Method | Review Status |
|---|---|---|---|---|---|
| `olist_products` | `product_id` | `Product` | Generated UUID | `SOURCE_PRIMARY_KEY` | `APPROVED` |

**Evidence:** Source `product_id` is documented as the primary identifier in the original Olist schema; it uniquely identifies a product in the Brazilian marketplace.

**Transformation notes:**
- Source `product_category_name` (Portuguese) is not directly mapped; a separate lookup or manual review assigns one of the seven canonical categories: `electronics`, `fashion`, `home`, `grocery`, `books`, `sports`, `other`.
- Brazilian product names are retained in the source; canonical `name` may require manual translation or labeling.

---

### 2. Customers

| Source Entity | Source Primary Key | Canonical Entity | Canonical ID | Mapping Method | Review Status |
|---|---|---|---|---|---|---|
| `olist_customers` | `customer_unique_id` | `Customer` | Generated UUID | `SOURCE_PRIMARY_KEY` | `APPROVED` |

**Evidence:** `customer_unique_id` is the documented stable identifier across multiple purchases in the original Olist dataset.

**Transformation notes:**
- Source includes Brazilian city and state; these are retained verbatim in `city` and `state` columns.
- No email is provided in the sample Olist dataset; `email` is generated as `{customer_unique_id}@historical.example.com` for schema compliance.
- Currency, timezone and geography remain distinct: the source is Brazilian; the canonical schema is Indian.

---

### 3. Orders

| Source Entity | Source Primary Key | Canonical Entity | Canonical ID | Mapping Method | Review Status |
|---|---|---|---|---|---|---|
| `olist_orders` | `order_id` | `Order` | Generated UUID | `SOURCE_PRIMARY_KEY` | `APPROVED` |

**Evidence:** `order_id` is the documented primary identifier for orders in the original Olist schema.

**Foreign key mappings:**
- `customer_id` (source) → linked to canonical `Customer` via approved `customer_unique_id` mapping.

**Transformation notes:**
- Source `order_purchase_timestamp` → `placed_at` (converted to UTC).
- Source `order_status` values (`delivered`, `shipped`, `canceled`, etc.) are deterministically mapped to one of the five canonical statuses: `pending`, `confirmed`, `shipped`, `delivered`, `cancelled`.
- Source amounts are in **BRL**; they are **not converted** to INR. Provenance records will mark the data origin as `HISTORICAL`, preserving the source currency in metadata.
- `total_amount_inr` is populated with the BRL value directly for schema compliance; analytics must acknowledge the currency mismatch and exclude cross-currency aggregation.

---

### 4. Order Items

| Source Entity | Source Primary Key | Canonical Entity | Canonical ID | Mapping Method | Review Status |
|---|---|---|---|---|---|---|
| `olist_order_items` | `order_id + order_item_id` | `OrderItem` | Generated UUID | `DOCUMENTED_FOREIGN_KEY` | `APPROVED` |

**Evidence:** The composite key `(order_id, order_item_id)` uniquely identifies line items in the source schema.

**Foreign key mappings:**
- `order_id` (source) → linked to canonical `Order` via approved `order_id` mapping.
- `product_id` (source) → linked to canonical `Product` via approved `product_id` mapping.

**Transformation notes:**
- Source `price` → `price_inr` (retains BRL value; provenance marks the record as historical).
- `shipping_limit_date` and `freight_value` are not mapped; these are source-specific logistics fields.

---

## Provenance Record Example

For every published canonical record, a `provenance_records` row is created:

```json
{
  "record_origin": "HISTORICAL",
  "dataset_version_id": "<UUID of registered Olist version>",
  "ingestion_batch_id": "<UUID of staging batch>",
  "source_record_id": "olist_orders.order_id=abc123",
  "mapping_version": "olist_to_canonical_v1",
  "transform_version": "phase4_demo_v1",
  "scenario_id": null,
  "simulation_run_id": null,
  "generator_version": null,
  "seed": null
}
```

---

## Unmapped Source Tables

The following Olist tables are **not mapped** in this Phase 4 demonstration:

- `olist_sellers`: not modeled in the canonical schema.
- `olist_geolocation`: Brazilian ZIP code data; not applicable to the fictional Indian operation.
- `olist_order_payments`: payment method is not part of the minimal canonical schema.
- `olist_order_reviews`: customer reviews are not modeled in Phase 4.

---

## Review and Approval Flow

1. An administrator registers the Olist dataset source and version via `POST /api/v1/ingestion/sources`.
2. Each entity mapping decision is registered via `POST /api/v1/ingestion/sources/{source_id}/mappings`.
3. Mappings remain `PENDING_REVIEW` until an administrator reviews them via `POST /api/v1/ingestion/mappings/{mapping_id}/review`.
4. Approved mappings permit subsequent staging and publication; rejected mappings block canonical record creation.

---

## Phase 4 Acceptance

Phase 4 delivers:
- ✅ Governed source registration
- ✅ Checksum verification
- ✅ CSV profiling
- ✅ Staging with quarantine
- ✅ Batch tracking
- ✅ Reviewed source-entity mappings
- ✅ Provenance schema
- ✅ Canonical business schema
- ✅ Documented mapping example (this file)
- ⚠️ **Publication placeholder only** (actual transformation deferred to Phase 5)

No real Olist dataset is included in this repository. The mapping is a **design artifact** demonstrating the governed ingestion flow.
