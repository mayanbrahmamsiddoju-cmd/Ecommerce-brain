"""Compare Olist source reconciliation with independently aggregated SQLite rows."""

import csv
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from app.ingestion.catalog import DatasetSelection
from app.ingestion.olist_acquisition import FILES
from app.ingestion.olist_reconciliation import reconcile_olist_statuses

ROOT = Path(__file__).resolve().parents[2] / "data"
MANIFEST = ROOT / "manifests/olist_commerce/archive-967e41e04fc3.json"
RAW = ROOT / "raw/olist_commerce/archive-967e41e04fc3"


@pytest.mark.skipif(
    not MANIFEST.is_file() or not RAW.is_dir(), reason="Local Olist files unavailable"
)
def test_real_source_totals_match_independent_sqlite():
    selection = DatasetSelection.model_validate_json(
        MANIFEST.read_text(encoding="utf-8")
    )
    results = reconcile_olist_statuses(selection.manifest, RAW)
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE orders (id TEXT PRIMARY KEY, status TEXT NOT NULL)")
        db.execute(
            "CREATE TABLE items (order_id TEXT NOT NULL, cents INTEGER NOT NULL)"
        )
        with (RAW / FILES[0]).open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.DictReader(stream)
            db.executemany(
                "INSERT INTO orders VALUES (?, ?)",
                ((row["order_id"], row["order_status"]) for row in rows),
            )
        with (RAW / FILES[1]).open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.DictReader(stream)
            db.executemany(
                "INSERT INTO items VALUES (?, ?)",
                ((row["order_id"], int(Decimal(row["price"]) * 100)) for row in rows),
            )
        sql = """
            SELECT o.status, COUNT(DISTINCT o.id),
                   COUNT(DISTINCT CASE WHEN i.order_id IS NULL THEN o.id END),
                   COUNT(i.order_id), COALESCE(SUM(i.cents), 0)
            FROM orders o LEFT JOIN items i ON i.order_id = o.id
            GROUP BY o.status ORDER BY o.status
        """
        expected = db.execute(sql).fetchall()
    actual = [
        (
            r.status,
            r.orders,
            r.orders_without_items,
            r.item_rows,
            int(r.merchandise_brl * 100),
        )
        for r in results
    ]
    assert actual == expected
