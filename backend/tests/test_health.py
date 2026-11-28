import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.anyio


async def test_healthz_reaches_the_database(client: AsyncClient) -> None:
    r = await client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
