import hashlib
from decimal import Decimal

import pytest

from app.ingestion.manifests import DatasetSourceManifest
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from app.ingestion.olist_reconciliation import (
    ReconciliationError,
    reconcile_olist_statuses,
)


def manifest_for(root, orders, items):
    files = []
    for name, contents in ((FILES[0], orders), (FILES[1], items)):
        (root / name).write_bytes(contents)
        files.append({"path": name, "sha256": hashlib.sha256(contents).hexdigest()})
    return DatasetSourceManifest.model_validate(
        {
            "source_name": SOURCE_NAME,
            "publisher": "fixture",
            "source_url": "https://example.com",
            "license_id": "fixture",
            "license_url": "https://example.com/license",
            "attribution_text": "fixture",
            "usage_restrictions": "test",
            "retrieved_at": "2025-01-01T00:00:00Z",
            "source_version": "fixture",
            "files": files,
            "geography": "Brazil",
            "currency": "BRL",
        }
    )


def test_source_totals_exclude_freight_and_count_missing_items(tmp_path):
    manifest = manifest_for(
        tmp_path,
        b"order_id,order_status\na,delivered\nb,canceled\nc,delivered\n",
        b"order_id,order_item_id,price,freight_value\na,1,12.30,99.00\na,2,2.00,3.00\n",
    )
    results = {
        result.status: result for result in reconcile_olist_statuses(manifest, tmp_path)
    }
    assert results["delivered"].orders == 2
    assert results["delivered"].orders_without_items == 1
    assert results["delivered"].item_rows == 2
    assert results["delivered"].merchandise_brl == Decimal("14.30")
    assert results["canceled"].orders_without_items == 1
    assert "order_id" not in repr(results["delivered"])


@pytest.mark.parametrize(
    ("orders", "items", "error"),
    [
        (
            b"order_id,order_status\na,delivered\na,delivered\n",
            b"order_id,order_item_id,price\n",
            "Duplicate order",
        ),
        (
            b"order_id,order_status\na,delivered\n",
            b"order_id,order_item_id,price\na,1,1.00\na,1,1.00\n",
            "Duplicate order item",
        ),
        (
            b"order_id,order_status\na,delivered\n",
            b"order_id,order_item_id,price\nb,1,1.00\n",
            "unknown order",
        ),
        (
            b"order_id,order_status\na,delivered\n",
            b"order_id,order_item_id,price\na,1,NaN\n",
            "Invalid item price",
        ),
        (
            b"order_id,order_status\na,delivered\n",
            b"order_id,order_item_id,price\na,1\n",
            "Malformed",
        ),
    ],
)
def test_rejects_bad_source_rows(tmp_path, orders, items, error):
    manifest = manifest_for(tmp_path, orders, items)
    with pytest.raises(ReconciliationError, match=error):
        reconcile_olist_statuses(manifest, tmp_path)


def test_rejects_changed_source(tmp_path):
    manifest = manifest_for(
        tmp_path,
        b"order_id,order_status\na,delivered\n",
        b"order_id,order_item_id,price\n",
    )
    (tmp_path / FILES[0]).write_text("changed", encoding="utf-8")
    with pytest.raises(ReconciliationError, match="verification"):
        reconcile_olist_statuses(manifest, tmp_path)
