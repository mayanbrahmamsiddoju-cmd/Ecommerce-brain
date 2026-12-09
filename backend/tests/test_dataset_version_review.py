from app.ingestion.catalog import review_for_version, update_version_review


def test_reviews_are_retained_and_bound_to_each_version():
    original = {"status": "SELECTED", "dataset_version_id": "v1"}
    updated = update_version_review(original, "v2", {"status": "PENDING_REVIEW"})
    assert review_for_version(updated, "v1") == {"status": "SELECTED"}
    assert review_for_version(updated, "v2") == {"status": "PENDING_REVIEW"}
    assert review_for_version(updated, "v3") is None
    rejected = update_version_review(updated, "v1", {"status": "DECLINED"})
    assert review_for_version(rejected, "v1") == {"status": "DECLINED"}
    assert review_for_version(rejected, "v2") == {"status": "PENDING_REVIEW"}


def test_unbound_legacy_review_does_not_approve_any_version():
    assert review_for_version({"status": "SELECTED"}, "v1") is None
