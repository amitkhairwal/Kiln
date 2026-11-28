import os

# Must be set before kiln.main is imported, which refuses to start without it.
os.environ.setdefault("JWT_SECRET", "test-secret-at-least-32-bytes-long-ok")

from collections.abc import AsyncIterator, Awaitable, Callable  # noqa: E402

import fakeredis  # noqa: E402
import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import (  # noqa: E402
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool  # noqa: E402

from kiln import config  # noqa: E402
from kiln.config import DATABASE_URL  # noqa: E402
from kiln.db import get_session  # noqa: E402
from kiln.driver import Driver  # noqa: E402
from kiln.main import app  # noqa: E402
from kiln.ratelimit import get_redis  # noqa: E402
from kiln.reconciler import reconcile_one  # noqa: E402
from tests.fake_driver import FakeDriver  # noqa: E402

Headers = dict[str, str]
Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def sessions() -> AsyncIterator[Sessions]:
    # Each test gets its own event loop, so pooled asyncpg connections can't be shared across them.
    engine = create_async_engine(DATABASE_URL, poolclass=NullPool)
    async with engine.begin() as conn:
        # plans are seeded by the migration, so they stay.
        await conn.execute(
            text(
                "truncate users, api_keys, instances, instance_events, "
                "idempotency_keys restart identity cascade"
            )
        )
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture(autouse=True)
def generous_rate_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    # Tests make far more requests than a person would. test_ratelimit.py sets its own.
    monkeypatch.setattr(config, "USER_RATE", (100_000, 100_000.0))
    monkeypatch.setattr(config, "AUTH_RATE", (100_000, 100_000.0))


@pytest.fixture
async def redis() -> AsyncIterator[fakeredis.FakeAsyncRedis]:
    r = fakeredis.FakeAsyncRedis()
    yield r
    await r.aclose()


@pytest.fixture
async def client(sessions: Sessions, redis: fakeredis.FakeAsyncRedis) -> AsyncIterator[AsyncClient]:
    async def session_for_test() -> AsyncIterator[AsyncSession]:
        async with sessions() as s:
            yield s

    app.dependency_overrides[get_session] = session_for_test
    app.dependency_overrides[get_redis] = lambda: redis
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def login(client: AsyncClient) -> Callable[[str], Awaitable[Headers]]:
    async def _login(email: str) -> Headers:
        creds = {"email": email, "password": "correct horse"}
        assert (await client.post("/auth/signup", json=creds)).status_code == 201
        token = (await client.post("/auth/login", json=creds)).json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    return _login


@pytest.fixture
def driver() -> FakeDriver:
    return FakeDriver()


@pytest.fixture
def settle(sessions: Sessions) -> Callable[[Driver], Awaitable[int]]:
    """Run the worker until nothing is pending. Returns how many instances it handled."""

    async def _settle(drv: Driver) -> int:
        handled = 0
        while await reconcile_one(sessions, drv):
            handled += 1
            assert handled < 50, "worker never settled"
        return handled

    return _settle
