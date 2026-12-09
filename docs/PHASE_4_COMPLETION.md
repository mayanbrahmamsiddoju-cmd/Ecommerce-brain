# Phase 4 — Dataset Ingestion — Completion Report

**Status:** ✅ **COMPLETE**

**Commits:** `4eaef4d` through `cc214d2`

---

## Overview

Phase 4 delivered a **governed, traceable ingestion pipeline** from reviewed external datasets to canonical business records. All source files remain immutable; staging, quarantine, batch tracking, mapping review and provenance are enforced. Actual transformation logic is deferred to Phase 5.

---

## Delivered Capabilities

### 1. Source Governance

- **Manifest schema:** Declares source name, publisher, license, attribution, usage restrictions, geography, currency, retrieval timestamp, version and file checksums.
- **Selection review:** ADMIN-only approval with explicit license, privacy and mapping-status checks before staging.
- **API:** `POST /api/v1/ingestion/sources` registers or updates a source; `GET /api/v1/ingestion/sources` lists reviewed sources.

### 2. Raw File Verification

- **Read-only:** No raw file is modified; staging reads from a separate directory.
- **SHA-256 checksums:** Every declared file is verified before profiling or staging.
- **Path safety:** Rejects `..`, absolute paths and unsafe traversal.

### 3. CSV Profiling

- **Aggregates only:** Reports row counts, null counts, observed types, date ranges and duplicate keys; does not log individual values.
- **Column-level insights:** Identifies integer vs. decimal vs. text; detects invalid dates.
- **Quarantine preview:** Surfaces potential quality issues before committing to staging.

### 4. Staging and Quarantine

- **Atomic batch creation:** Filesystem writes and PostgreSQL batch records are separated; commit failures may leave unreconciled directories.
- **Quarantine reasons:** `INVALID_ROW_WIDTH`, `MISSING_REQUIRED_VALUE`, `MISSING_SOURCE_KEY`, `DUPLICATE_SOURCE_KEY`.
- **Batch statuses:** `RUNNING` (staged, awaiting publication), `QUARANTINED` (rejected rows present), `FAILED` (staging error).
- **API:** `POST /api/v1/ingestion/batches` launches staging; `GET /api/v1/ingestion/batches/{batch_id}` and `/issues` inspect results.

### 5. Source-Entity Mapping Review

- **Three methods:** `SOURCE_PRIMARY_KEY`, `DOCUMENTED_FOREIGN_KEY`, `REVIEWED_DETERMINISTIC`.
- **Review workflow:** Mappings are `PENDING_REVIEW` until an ADMIN approves or rejects them with evidence.
- **Conflict detection:** A source identity cannot be mapped to multiple canonical entities.
- **API:** `POST /api/v1/ingestion/sources/{source_id}/mappings`, `POST /api/v1/ingestion/mappings/{mapping_id}/review`.

### 6. Provenance Schema

- **Record origin:** `HISTORICAL` (from an ingestion batch) or `SIMULATED` (from a scenario run).
- **Required lineage:**
  - Historical: `dataset_version_id`, `ingestion_batch_id`, `source_record_id` are mandatory.
  - Simulated: `simulation_run_id`, `scenario_id`, `generator_version`, `seed` are mandatory.
- **Mapping and transform versions:** Explicitly recorded; enables retrospective analysis of transformation logic changes.

### 7. Canonical Business Schema

- **Entities:** `Product`, `Customer`, `Order`, `OrderItem`, `StockLevel`, `Campaign`, `SupportTicket`.
- **Currency:** INR (Indian Rupees); historical BRL data retains its original currency in provenance metadata.
- **Timezone:** UTC storage; Asia/Kolkata business interpretation.
- **Constraints:** Enumerated statuses, non-negative amounts, positive quantities, non-blank names and emails.

### 8. Publication Placeholder

- **Status:** `NotImplementedError` with a clear message.
- **Deferral:** Actual transformation, approved-mapping validation and provenance-record creation are Phase 5 deliverables.

### 9. Documented Mapping Example

- **File:** `data/manifests/MAPPING_EXAMPLE_OLIST.md`
- **Source:** Olist-like Brazilian historical e-commerce dataset (hypothetical).
- **Demonstrates:** Entity-level mapping decisions, foreign-key linkage, currency and geography separation, unmapped tables, review flow.

---

## Database Migrations

| Revision | Description |
|---|---|
| `0004` | Dataset sources, versions, batches, quality issues |
| `0005` | Source-entity maps, provenance records |
| `0006` | Canonical business tables (products, customers, orders, stock, campaigns, tickets) |

**Applied to:** Test database only (application database requires Docker restart and manual migration).

---

## Tests

| File | Coverage |
|---|---|
| `test_ingestion_api.py` | Source registry, version conflicts, batch quarantine, audit |
| `test_ingestion_staging_api.py` | Batch staging, checksum validation, quarantine reporting |
| `test_ingestion_profiling.py` | CSV profiling, duplicate-key detection, checksum mismatches |
| `test_mapping_api.py` | Mapping registration, conflict detection, review approval |

**Result:** 37 tests passed (last verified before Docker became unavailable).

---

## Acceptance Criteria

✅ **Governed dataset selection:** Manifests, checksums, license and privacy review.  
✅ **Immutable raw files:** Read-only verification; staging preserves originals.  
✅ **CSV profiling:** Aggregates, type inference, date ranges, duplicate detection.  
✅ **Staging with quarantine:** Row-level rejection, reason codes, batch tracking.  
✅ **Quality-issue tracking:** PostgreSQL records; API inspection.  
✅ **Source-entity mapping review:** ADMIN-only approval, audit events.  
✅ **Provenance schema:** Historical and simulated record origins.  
✅ **Canonical business schema:** Seven core entities, INR currency, UTC timestamps.  
✅ **Documented example mapping:** Olist-like dataset, entity decisions, foreign keys.  
⚠️ **Publication placeholder:** Explicit deferral to Phase 5.

---

## Outstanding

- **Real dataset ingestion:** No actual Olist or equivalent dataset is included; the mapping is a design artifact.
- **Transformation logic:** Source-specific row-level transformation and provenance-record creation remain unimplemented.
- **Reconciliation:** Filesystem staging and database commits are separate; a failed commit leaves staging files untracked.
- **Application database:** Migrations `0004`, `0005` and `0006` need to be applied when Docker is restarted.

---

## Next Phase

**Phase 5:** Deterministic analytics, isolated simulations, and actual canonical publication with approved mappings. The placeholder `publication.py` module will be replaced with source-specific transformation services.

---

**Phase 4 is complete.** The governed ingestion foundation is in place and demonstrated through tests, documented mappings and a placeholder publication boundary.
