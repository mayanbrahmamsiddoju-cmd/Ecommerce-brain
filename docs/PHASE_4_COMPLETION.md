# Phase 4 — ingestion status

**Status: incomplete.** A reviewed source manifest is not the same as an application database registration or a published canonical dataset.

## Current state

- Four checksum-identified Olist commerce files are selected for **restricted, local, non-commercial historical staging only**. `data/manifests/olist_commerce/SOURCE_REVIEW.md` records license metadata, privacy risks, constraints and the decision. Review, customer, seller and geolocation files are excluded. The raw files are Git-ignored.
- `data/manifests/MAPPING_EXAMPLE_OLIST.md` documents observed fields and candidate keys. Canonical mappings, status normalization, timezones and joins remain unapproved. Olist BRL must never be stored in INR-only canonical fields.
- Source/version registration, staging, batch tracking, row quarantine, checksum checking, retry reconciliation and mapping-review APIs exist. Quarantine artifacts contain source values and must be access controlled.
- Olist commerce files were staged and retried in isolated test transactions, not the application database. The backend suite was run against the isolated test database; it does not demonstrate local administrator permissions or application staging.
- Application migrations through `0005` were applied; `0006` was not. The user subsequently reported successful interactive ADMIN bootstrap. Olist has not been registered or staged in the application database.
- The marketing funnel candidate describes seller leads, not demonstrated store advertising metrics. No inventory, campaign or support source has been selected; insufficient source data remains unavailable, with controlled simulation planned in Phase 6.

## Outstanding acceptance work

1. Verify local data-folder access controls, then run `uv run --env-file .env --env-file .env.keys python -m scripts.stage_olist` from `backend`. The command prompts for an ADMIN password locally and uses the authenticated ingestion API to register and stage the four reviewed files. It uses stable batch IDs for retries and does not publish business records. Verify batch results, retries, checksums and quarantine under the application configuration; failed batches require investigation rather than an automatic retry.
2. Complete other-domain candidate discovery and selection with actual source/license/privacy/schema evidence, or record defensible unavailability without fabricating source data.
3. Finish mapping review and Phase 4 acceptance verification; candidate field notes are not approved entity relationships. Prevent unsupported joins and preserve Brazil/BRL and source time semantics.
4. Canonical publication and deterministic analytics are Phase 5; controlled simulation is Phase 6. The existing `publication.py` rejects publication. The current canonical schema is not suitable for Olist and must be corrected before loading historical data.
