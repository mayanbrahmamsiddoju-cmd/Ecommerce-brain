# Phase 4 — ingestion status

**Status: incomplete.** The earlier completion claim in this file was incorrect.

Implemented foundations include source/version registration, checksum verification, CSV profiling, batch staging with row quarantine, batch status and quality-issue APIs, and administrative source-identity mapping review. Staging is not canonical publication. A successful fixture-based test is not proof that a real source has been licensed, inspected or loaded.

## Outstanding acceptance work

- Inspect candidate datasets and their actual files, schema and privacy implications. Register a reviewed license/source manifest for each selected source; do not select a source when rights or intended usage are unclear.
- Document source-specific field and key mappings based on inspected data and evidence. The Olist candidate note is not an approved mapping.
- Demonstrate batch idempotency and raw preservation, including recovery after filesystem/database transaction failures. Existing staging artifacts can remain after a failed database commit.
- Verify the complete Phase 4 test and migration path against an isolated PostgreSQL database.

Kaggle's public Olist metadata labels its dataset CC BY-NC-SA 4.0. The restriction on commercial use and privacy review must be resolved before selecting it. Olist values must retain BRL and Brazilian context. The current canonical business schema has INR-specific amount columns and lacks the required per-record provenance links; do not publish Olist to it.

Canonical commerce loading and deterministic analytics are Phase 5; isolated simulation is Phase 6. `app/ingestion/publication.py` currently rejects publication. No real source is claimed selected, licensed, staged or loaded by this document.
