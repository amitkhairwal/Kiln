import os

# Must be set before kiln.main is imported, which refuses to start without it.
os.environ.setdefault("JWT_SECRET", "test-secret-at-least-32-bytes-long-ok")

from collections.abc import AsyncIterator, Awaitable, Callable  # noqa: E402

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from kiln.config import DATABASE_URL  # noqa: E402
from kiln.db import get_session  # noqa: E402
from kiln.main import app  # noqa: E402

Headers = dict[str, str]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    # Each test gets its own event loop, so pooled asyncpg connections can't be shared across them.
    engine = create_async_engine(DATABASE_URL, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def session_for_test():  # type: ignore[no-untyped-def]
        async with sessions() as s:
            yield s

    app.dependency_overrides[get_session] = session_for_test
    async with engine.begin() as conn:
        # plans are seeded by the migration, so they stay.
        await conn.execute(text("truncate users, api_keys restart identity cascade"))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()
    await engine.dispose()


@pytest.fixture
def login(client: AsyncClient) -> Callable[[str], Awaitable[Headers]]:
    async def _login(email: str) -> Headers:
        creds = {"email": email, "password": "correct horse"}
        assert (await client.post("/auth/signup", json=creds)).status_code == 201
        token = (await client.post("/auth/login", json=creds)).json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    return _login
