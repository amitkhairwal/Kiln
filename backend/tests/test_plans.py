import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.anyio


async def test_catalog_is_public_and_cheapest_first(client: AsyncClient) -> None:
    r = await client.get("/plans")
    body = r.json()
    assert [p["id"] for p in body["data"]] == ["kiln-nano", "kiln-small", "kiln-medium"]
    assert (body["page"], body["pages"], body["results"]) == (1, 1, 3)


async def test_pagination(client: AsyncClient) -> None:
    body = (await client.get("/plans", params={"page": 2, "page_size": 2})).json()
    assert [p["id"] for p in body["data"]] == ["kiln-medium"]
    assert (body["page"], body["pages"], body["results"]) == (2, 2, 3)
