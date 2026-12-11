"""The local review command must use the authenticated ingestion API."""

from uuid import uuid4, uuid5

import pytest

from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from scripts.review_olist_mappings import review


class Response:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self.body = body or {}

    def json(self):
        return self.body


class Client:
    def __init__(self, version_id, selected=True):
        self.version_id = version_id
        self.source_id = str(uuid4())
        self.selected = selected
        self.reviewed = []
        self.logged_out = False
        self.batches = {
            str(uuid5(version_id, f"olist-candidate-v1:staging-v1:{name}")): name
            for name in FILES
        }

    def get(self, url, **kwargs):
        if url.endswith("/sources"):
            return Response(
                200,
                {
                    "items": [
                        {
                            "id": self.source_id,
                            "name": SOURCE_NAME,
                            "selection_review": {
                                "dataset_version_id": str(self.version_id),
                                "status": "SELECTED"
                                if self.selected
                                else "PENDING_REVIEW",
                            },
                        }
                    ],
                    "next_offset": None,
                },
            )
        name = self.batches[url.rsplit("/", 1)[-1]]
        return Response(
            200,
            {
                "dataset_version_id": str(self.version_id),
                "mapping_version": "olist-candidate-v1",
                "transform_version": "staging-v1",
                "rows_read": 1,
                "rows_accepted": 1,
                "rows_rejected": 0,
                "validation_summary": {
                    "request": {"file_name": name},
                    "staging_completed": True,
                    "artifact_sha256": {"staged.jsonl": "a" * 64},
                },
            },
        )

    def post(self, url, **kwargs):
        if url.endswith("/login"):
            return Response(200, {"access_token": "fixture", "csrf_token": "csrf"})
        if url.endswith("/logout"):
            self.logged_out = True
            return Response(204)
        assert kwargs["json"]["staged_sha256"] == "a" * 64
        self.reviewed.append(url)
        return Response(200, {"examined": 1, "approved": 1})


def test_reviews_four_batches_through_api():
    version_id = uuid4()
    client = Client(version_id)
    review(client, "admin@example.com", "fixture", version_id)
    assert len(client.reviewed) == 4
    assert client.logged_out


def test_rejects_unselected_version_and_logs_out():
    version_id = uuid4()
    client = Client(version_id, selected=False)
    with pytest.raises(RuntimeError, match="not selected"):
        review(client, "admin@example.com", "fixture", version_id)
    assert not client.reviewed
    assert client.logged_out
