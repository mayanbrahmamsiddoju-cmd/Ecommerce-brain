# Phase 4 — ingestion status

**Status: incomplete.** The earlier completion claim in this file was incorrect.

Implemented foundations include source/version registration, checksum verification, CSV profiling, batch staging with row quarantine, batch status and quality-issue APIs, and administrative source-identity mapping review. Staging is not canonical publication. A successful fixture-based test is not proof that a real source has been licensed, inspected or loaded.

## Outstanding acceptance work

- Olist's downloadable archive was inspected read-only; its observed schema and quality caveats are in `data/manifests/MAPPING_EXAMPLE_OLIST.md`. Complete the license, intended-use and privacy review before selecting it; review other candidate domains separately.
- Document source-specific field and key mappings based on inspected data and evidence. The Olist candidate note is not an approved mapping.
- Completed batches verify artifact hashes on retry. An orphaned batch from a rolled-back transaction can be recovered only when all artifacts exactly match regenerated output from checksum-verified raw data and the same registered dataset version and mapping/transform versions. Mismatches and older incompatible orphan artifacts remain conflicts for operator review.
- Verify the complete Phase 4 test and migration path against an isolated PostgreSQL database.

Kaggle's public Olist metadata labels its dataset CC BY-NC-SA 4.0. The restriction on commercial use and privacy review must be resolved before selecting it. Olist values must retain BRL and Brazilian context. The current canonical business schema has INR-specific amount columns and lacks the required per-record provenance links; do not publish Olist to it.

Canonical commerce loading and deterministic analytics are Phase 5; isolated simulation is Phase 6. `app/ingestion/publication.py` currently rejects publication. No real source is claimed selected, licensed, staged or loaded by this document.
