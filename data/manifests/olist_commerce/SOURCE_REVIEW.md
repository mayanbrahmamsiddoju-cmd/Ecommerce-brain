# Olist commerce source review — restricted historical staging

## Decision and scope

The project owner confirmed non-commercial use. The four files in `archive-967e41e04fc3.json` are selected for **local, non-commercial historical staging only**. This technical review does not authorize publication, redistribution, canonical loading or cross-source joins. Any broader use needs a fresh review, including legal review where appropriate.

- Publisher: Olist; source: https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce
- Kaggle source metadata identifies the license as [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). Preserve attribution and comply with applicable non-commercial and share-alike conditions. Do not assume this review is a legal determination.
- Archive SHA-256: `967e41e04fc306fe604e2a693f488995a8b41e5047418f8a5c8e4abd6deca784`. Individual file hashes are in the selection manifest. The manifest timestamp came from the archive's filesystem modification time, not a verified download timestamp.
- Geography: Brazil; currency: BRL; order purchase source calendar dates observed: 2016-09-04 through 2018-10-17. Naive source timestamps must not be interpreted as UTC or India time without source evidence.

## Privacy and handling

The source describes its data as anonymized; the selected files nonetheless contain order, customer and seller identifiers that must be treated as potentially linkable pseudonymous data. The orders file includes `customer_id`, and order items include `seller_id`; excluding the customer and seller CSVs does not remove those identifiers. Restrict local raw, temporary, staging and quarantine files to authorized users, do not commit or log rows, and do not send IDs or rows to an LLM or tracing service. Local access-control permissions and retention policy require operator verification; this record does not claim they are enforced by the application.

Review text, customer, seller, geolocation and category translation files are not selected. Review text may contain personal information. The selected source does not establish inventory availability, advertising performance, product views, support tickets, or an Indian business history.

## Mapping boundary

The inspected field/key candidates and observed quality issues are listed in `../MAPPING_EXAMPLE_OLIST.md`. The source order, item, payment and product keys may be retained for staged records; candidate cross-file relationships are not automatically approved. Preserve source identifiers, source row numbers, version and checksums. Retain BRL values and source timestamp strings. Status normalization, joins, timezone interpretation and canonical conversion require explicit Phase 5 review and validation; no record may be published into INR-only fields.

## Other domains

- **Marketing candidate:** [Olist Marketing Funnel](https://www.kaggle.com/datasets/olistbr/marketing-funnel-olist), Kaggle API `https://www.kaggle.com/api/v1/datasets/view/olistbr/marketing-funnel-olist`, version 2, last updated 2018-11-16; metadata states CC BY-NC-SA 4.0 and seller leads sampled from 2017-06 to 2018-06. **Not selected:** this describes seller acquisition rather than store campaign spend/impressions/clicks. Its files, privacy and exact schema were not inspected; do not assert it supports campaign KPIs or use its suggested seller join without review.
- **Inventory:** no reviewed source has been selected. Olist orders/items do not establish historical stock balances or movements. Deterministic simulated inventory is planned in Phase 6.
- **Support:** Olist reviews are a candidate customer signal, not support tickets. They remain excluded because free text can contain personal data; no reviewed support-ticket source has been selected. Controlled simulated support data is planned in Phase 6.

An unselected domain is unavailable, not a fabricated source or evidence of absence. Further public source discovery and review remain open; simulation does not retroactively make historical claims.
