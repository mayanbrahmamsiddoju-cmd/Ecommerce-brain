from uuid import uuid4

import pytest

from app.ingestion.staging_service import StagingBatchConflict, _artifact_hashes


def test_artifact_hashes_detect_changes_and_missing_files(tmp_path):
    batch_id = uuid4()
    batch = tmp_path / str(batch_id)
    batch.mkdir()
    for name in ("manifest.json", "staged.jsonl", "quarantine.jsonl"):
        (batch / name).write_bytes(name.encode())

    original = _artifact_hashes(tmp_path, batch_id)
    assert len(original) == 3
    (batch / "staged.jsonl").write_bytes(b"altered")
    assert _artifact_hashes(tmp_path, batch_id) != original
    (batch / "quarantine.jsonl").unlink()
    with pytest.raises(StagingBatchConflict):
        _artifact_hashes(tmp_path, batch_id)
