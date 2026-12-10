import json
from pathlib import Path
from uuid import uuid4

import pytest

from app.ingestion.catalog import DatasetSelection
from scripts.stage_olist import stage


class Response:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self.payload = payload

    def json(self):
        return self.payload


class FakeClient:
    def __init__(self):
        self.source = str(uuid4())
        self.version = str(uuid4())
        self.batches = []
        self.logout_count = 0

    def get(self, url, **kwargs):
        assert url == "/api/v1/ingestion/sources"
        assert kwargs["headers"]["Authorization"] == "Bearer access"
        return Response(
            200,
            {
                "items": [{"id": self.source, "name": "olist_commerce"}],
                "next_offset": None,
            },
        )

    def post(self, url, **kwargs):
        if url.endswith("/login"):
            return Response(200, {"access_token": "access", "csrf_token": "csrf"})
        if url.endswith("/logout"):
            assert kwargs["headers"]["X-CSRF-Token"] == "csrf"
            self.logout_count += 1
            return Response(204)
        assert kwargs["headers"]["Authorization"] == "Bearer access"
        if url.endswith("/sources"):
            assert kwargs["json"]["source_id"] == self.source
            return Response(
                201, {"source_id": self.source, "dataset_version_id": self.version}
            )
        assert url.endswith("/batches")
        self.batches.append(kwargs["json"])
        return Response(
            200,
            {
                "status": "RUNNING",
                "staging_completed": True,
                "rows_read": 1,
                "rows_accepted": 1,
                "rows_rejected": 0,
            },
        )


def selection():
    root = Path(__file__).resolve().parents[2]
    path = root / "data/manifests/olist_commerce/archive-967e41e04fc3.json"
    return DatasetSelection.model_validate(json.loads(path.read_text(encoding="utf-8")))


def test_operator_reuses_source_and_batch_ids_without_printing_secrets(capsys):
    assert selection().retrieval_time_basis == "FILE_MODIFICATION_TIME"
    client = FakeClient()
    stage(client, selection(), "admin@example.com", "private-password")
    first = list(client.batches)
    stage(client, selection(), "admin@example.com", "private-password")
    assert len(first) == 4
    assert first == client.batches[4:]
    assert client.logout_count == 2
    output = capsys.readouterr().out
    assert "private-password" not in output and "access" not in output
    assert "staging_completed=True" in output
    assert "canonical validation and publication remain pending" in output


def test_rejects_pending_review_before_login():
    pending = selection().model_copy(update={"status": "PENDING_REVIEW"})
    with pytest.raises(ValueError, match="reviewed"):
        stage(FakeClient(), pending, "admin@example.com", "password")


def test_quarantined_batch_stops_and_logs_out(capsys):
    client = FakeClient()
    original_post = client.post

    def post(url, **kwargs):
        response = original_post(url, **kwargs)
        if url.endswith("/batches"):
            response.payload.update(status="QUARANTINED", rows_accepted=0, rows_rejected=1)
        return response

    client.post = post
    with pytest.raises(RuntimeError, match="quarantined"):
        stage(client, selection(), "admin@example.com", "private-password")
    assert len(client.batches) == 1
    assert client.logout_count == 1
    assert "Staging complete" not in capsys.readouterr().out


def test_login_error_does_not_include_response_or_credentials():
    client = FakeClient()
    client.post = lambda *args, **kwargs: Response(
        401, {"password": "private-password"}
    )
    with pytest.raises(RuntimeError, match="Login failed") as error:
        stage(client, selection(), "admin@example.com", "private-password")
    assert "private-password" not in str(error.value)
