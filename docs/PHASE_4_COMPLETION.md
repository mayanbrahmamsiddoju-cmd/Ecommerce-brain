# Phase 4 — ingestion status

**Status: ingestion foundation verified with limitations.** A reviewed staging manifest is not approval for canonical publication. The legacy Olist retrieval timestamp remains unverified; the local selection review now marks its basis as file modification time, and an authenticated registration retry is needed to persist that correction in the application catalog.

## Current state

- Four checksum-identified Olist commerce files are selected for **restricted, local, non-commercial historical staging only**. `data/manifests/olist_commerce/SOURCE_REVIEW.md` records license metadata, privacy risks, constraints and the decision. Review, customer, seller and geolocation files are excluded. The raw files are Git-ignored.
- `data/manifests/MAPPING_EXAMPLE_OLIST.md` documents observed fields and candidate keys; `data/manifests/olist_commerce/MAPPING_REVIEW.md` records field handling and publication gates. Canonical identity mappings, status normalization, timezones and joins remain unapproved. Olist BRL must never be stored in INR-only canonical fields.
- Source/version registration, staging, batch tracking, row quarantine, checksum checking, retry reconciliation and mapping-review APIs exist. Quarantine artifacts contain source values and must be access controlled.
- The user reported an authenticated application staging run for all four Olist files: 348,928 rows read and accepted, zero rejected by the configured staging rules. The four existing application batches were retried through the staging service in a rolled-back transaction: batch identity and raw/artifact checksums verified. This was not a repeat authenticated HTTP request. Staging does not validate all fields or publish canonical records.
- Application migrations through `0005` were previously applied; `0006` was not. The user reported successful interactive ADMIN bootstrap and source registration. No canonical Olist load is authorized.
- The marketing funnel candidate describes seller leads, not demonstrated store advertising metrics. An inventory candidate's actual CSV was profiled, but currency and generation provenance remain unresolved. No inventory, campaign or support source has been selected; insufficient source data remains unavailable, with controlled simulation planned in Phase 6.
- On this local Windows installation, inspected raw and staging directories list inherited access for the current user, Administrators and SYSTEM; representative files list inherited SYSTEM, Administrators and OWNER RIGHTS. This is not an exhaustive effective-access or retention audit.

## Phase 4 acceptance evidence

- Selected Olist source: license, restrictions, checksums and staging-only selection are recorded in the manifest and source review. The timestamp marked `retrieved_at` is not a verified download time; do not use it as such. Other candidate sources remain unselected for the reasons documented in the review.
- Raw integrity and batch idempotency: the local Olist files were staged and retried with checksums in isolated test transactions; the four existing application batches were also checked through the staging service in a rolled-back transaction.
- Mapping: field-level handling, key inspection and publication gates are documented in `MAPPING_REVIEW.md`. These are not approved canonical entity mappings.
- Quarantine and idempotency: the PostgreSQL-backed staging API test exercises rejected rows, reason codes, repeated and concurrent requests, tampered artifacts and recovery. Real Olist staging rejected no rows under the configured staging rules.
- Latest verification: 62 backend tests passed against the isolated test database, including local Olist tests; targeted Ruff checks passed. A Starlette TestClient deprecation warning remains.

## Remaining boundaries and operational follow-up

1. Re-register the unchanged version using the authenticated `scripts.stage_olist` command to persist the revised retrieval-time basis in the application review. This leaves the manifest checksum and batch identities intact. Until then the application catalog retains its prior review and the actual retrieval date is unknown.
2. Complete effective-access and retention review for all local raw, staging and quarantine artifacts before broader use; representative ACL inspection is not an exhaustive audit.
3. Inventory, marketing and support candidates remain unselected due to unresolved provenance, semantics, currency or privacy concerns. Treat those signals as unavailable, not zero or historical Olist facts; controlled simulation is planned for Phase 6.
4. Canonical publication and deterministic analytics are Phase 5. `publication.py` rejects publication. Fix the canonical schema, source-time semantics and provenance, review mapping decisions and validate loading before using Olist for analytics.
