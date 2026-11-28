from collections.abc import Awaitable, Callable

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.anyio

Login = Callable[[str], Awaitable[dict[str, str]]]


async def test_key_is_shown_once_and_works_as_credentials(
    client: AsyncClient, login: Login
) -> None:
    headers = await login("a@example.com")
    created = (await client.post("/api-keys", json={"name": "laptop"}, headers=headers)).json()
    assert created["key"].startswith("kn_")

    listed = (await client.get("/api-keys", headers=headers)).json()
    assert listed["results"] == 1
    assert "key" not in listed["data"][0]
    assert listed["data"][0]["prefix"] == created["key"][:10]

    r = await client.get("/me", headers={"Authorization": f"Bearer {created['key']}"})
    assert r.json()["email"] == "a@example.com"


async def test_deleted_key_stops_working(client: AsyncClient, login: Login) -> None:
    headers = await login("a@example.com")
    created = (await client.post("/api-keys", json={"name": "ci"}, headers=headers)).json()
    key_headers = {"Authorization": f"Bearer {created['key']}"}

    assert (await client.delete(f"/api-keys/{created['id']}", headers=headers)).status_code == 204
    assert (await client.get("/me", headers=key_headers)).status_code == 401


async def test_cannot_see_or_delete_someone_elses_key(client: AsyncClient, login: Login) -> None:
    alice = await login("alice@example.com")
    bob = await login("bob@example.com")
    key = (await client.post("/api-keys", json={"name": "alice's"}, headers=alice)).json()

    assert (await client.get("/api-keys", headers=bob)).json()["results"] == 0
    r = await client.delete(f"/api-keys/{key['id']}", headers=bob)
    assert r.status_code == 404
    # It must still exist for its owner.
    assert (await client.get("/api-keys", headers=alice)).json()["results"] == 1


async def test_listing_requires_auth(client: AsyncClient) -> None:
    assert (await client.get("/api-keys")).status_code == 401
