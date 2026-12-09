# Phase 4 — ingestion status

**Status: incomplete.** A reviewed source manifest is not the same as an application database registration or a published canonical dataset.

## Current state

- Four checksum-identified Olist commerce files are selected for **restricted, local, non-commercial historical staging only**. `data/manifests/olist_commerce/SOURCE_REVIEW.md` records license metadata, privacy risks, constraints and the decision. Review, customer, seller and geolocation files are excluded. The raw files are Git-ignored.
- `data/manifests/MAPPING_EXAMPLE_OLIST.md` documents observed fields and candidate keys; `data/manifests/olist_commerce/MAPPING_REVIEW.md` records field handling and publication gates. Canonical identity mappings, status normalization, timezones and joins remain unapproved. Olist BRL must never be stored in INR-only canonical fields.
- Source/version registration, staging, batch tracking, row quarantine, checksum checking, retry reconciliation and mapping-review APIs exist. Quarantine artifacts contain source values and must be access controlled.
- The user reported an authenticated application staging run for all four Olist files: 348,928 rows read and accepted, zero rejected by the configured staging rules. Staging does not validate all fields or publish canonical records. Raw checksums and retries were also exercised in isolated test transactions; an application-level retry has not been independently verified.
- Application migrations through `0005` were previously applied; `0006` was not. The user reported successful interactive ADMIN bootstrap and source registration. No canonical Olist load is authorized.
- The marketing funnel candidate describes seller leads, not demonstrated store advertising metrics. No inventory, campaign or support source has been selected; insufficient source data remains unavailable, with controlled simulation planned in Phase 6.

## Outstanding acceptance work

1. Verify local data-folder access controls and application-level batch retries and raw checksums. Invalid-row quarantine and idempotency have been exercised with fixtures in the isolated test database; the reported Olist application run contained no rejected rows.
2. Complete other-domain candidate discovery and selection with actual source/license/privacy/schema evidence, or record defensible unavailability without fabricating source data.
3. Complete Phase 4 acceptance verification. Field handling is documented, but candidate identity relationships are not approved mappings; prevent unsupported joins and preserve Brazil/BRL and source time semantics.
4. Canonical publication and deterministic analytics are Phase 5; controlled simulation is Phase 6. The existing `publication.py` rejects publication. The current canonical schema is not suitable for Olist and must be corrected before loading historical data.
