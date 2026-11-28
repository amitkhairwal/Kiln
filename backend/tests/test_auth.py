from collections.abc import Awaitable, Callable

import jwt
import pytest
from httpx import AsyncClient

from kiln import config

pytestmark = pytest.mark.anyio

Login = Callable[[str], Awaitable[dict[str, str]]]
CREDS = {"email": "amit@example.com", "password": "correct horse"}


async def test_signup_then_login(client: AsyncClient) -> None:
    r = await client.post("/auth/signup", json=CREDS)
    assert r.status_code == 201
    assert r.json() == {"id": 1, "email": "amit@example.com"}
    assert "password" not in r.text

    r = await client.post("/auth/login", json=CREDS)
    assert r.status_code == 200
    assert r.json()["token_type"] == "bearer"


async def test_email_is_case_insensitive(client: AsyncClient) -> None:
    await client.post("/auth/signup", json=CREDS)
    r = await client.post("/auth/signup", json={**CREDS, "email": "AMIT@example.com"})
    assert r.status_code == 409
    assert r.json() == {
        "errors": [{"reason": "An account with this email already exists", "field": "email"}]
    }


async def test_wrong_password_and_unknown_email_look_the_same(client: AsyncClient) -> None:
    await client.post("/auth/signup", json=CREDS)
    wrong = await client.post("/auth/login", json={**CREDS, "password": "wrong password"})
    unknown = await client.post("/auth/login", json={**CREDS, "email": "nobody@example.com"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


async def test_validation_errors_use_the_errors_shape(client: AsyncClient) -> None:
    r = await client.post("/auth/signup", json={"email": "not-an-email", "password": "short"})
    assert r.status_code == 422
    fields = {e["field"] for e in r.json()["errors"]}
    assert fields == {"email", "password"}


async def test_me_needs_credentials(client: AsyncClient) -> None:
    r = await client.get("/me")
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


async def test_me_with_jwt(client: AsyncClient, login: Login) -> None:
    headers = await login("a@example.com")
    r = await client.get("/me", headers=headers)
    assert r.json() == {"id": 1, "email": "a@example.com"}


async def test_tampered_and_expired_tokens_are_rejected(client: AsyncClient, login: Login) -> None:
    await login("a@example.com")
    other_secret = "a-different-secret-also-32-bytes-long"
    forged = jwt.encode({"sub": "1", "exp": 4_000_000_000}, other_secret, algorithm="HS256")
    expired = jwt.encode({"sub": "1", "exp": 1}, config.JWT_SECRET, algorithm="HS256")
    for token in (forged, expired):
        r = await client.get("/me", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401
