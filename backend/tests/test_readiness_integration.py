import asyncio
import os

import httpx
import pytest

from app.database.session import get_engine
from app.main import app


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_readiness_with_postgres(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    get_engine.cache_clear()

    async def request():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            return await client.get("/api/v1/ready")

    try:
        response = asyncio.run(request())
        assert response.status_code == 200
        assert response.json() == {"status": "ready"}
    finally:
        get_engine().dispose()
        get_engine.cache_clear()
