import asyncio
import contextlib

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from kiln import config
from kiln.api.auth import authenticate
from kiln.db import SessionDep
from kiln.models import Instance
from kiln.ratelimit import RedisDep, check
from kiln.stats import WATCH_TTL_SECONDS, channel, watch_key

router = APIRouter()

# How long a new socket has to send its token before it is dropped.
AUTH_TIMEOUT_SECONDS = 5.0
# How often the watch key is renewed. It must be well under WATCH_TTL_SECONDS.
WATCH_REFRESH_SECONDS = 5.0

# Close codes from 4000 up are free for an application to define.
UNAUTHORIZED = 4401
NOT_FOUND = 4404
TOO_MANY_REQUESTS = 4429


@router.websocket("/instances/{instance_id}/stats")
async def stats_socket(
    ws: WebSocket, instance_id: int, session: SessionDep, redis: RedisDep
) -> None:
    """Streams CPU and memory samples for one instance.

    A browser cannot set an Authorization header on a WebSocket, and putting the token in the URL
    would leave it in server logs. So the client connects first and sends {"token": ...} as its
    first message, a JWT or an API key.
    """
    await ws.accept()
    try:
        first = await asyncio.wait_for(ws.receive_json(), AUTH_TIMEOUT_SECONDS)
        token = first["token"]
        if not isinstance(token, str):
            raise TypeError("token must be a string")
    except (TimeoutError, KeyError, TypeError, ValueError, WebSocketDisconnect):
        await ws.close(UNAUTHORIZED)
        return

    user = await authenticate(session, token)
    if user is None:
        await ws.close(UNAUTHORIZED)
        return
    try:
        await check(redis, f"rl:user:{user.id}", config.USER_RATE)
    except HTTPException:
        await ws.close(TOO_MANY_REQUESTS)
        return

    # Same rule as the REST API: someone else's instance looks like one that does not exist.
    found = await session.scalar(
        select(Instance.id).where(
            Instance.id == instance_id, Instance.user_id == user.id, Instance.status != "deleted"
        )
    )
    if found is None:
        await ws.close(NOT_FOUND)
        return
    # Finished with the database. Hand the connection back instead of holding it for as long as
    # the browser keeps the page open.
    await session.close()

    pubsub = redis.pubsub()
    await pubsub.subscribe(channel(instance_id))  # before asking for samples, so none are missed

    async def keep_watching() -> None:
        while True:
            await redis.set(watch_key(instance_id), 1, ex=WATCH_TTL_SECONDS)
            await asyncio.sleep(WATCH_REFRESH_SECONDS)

    async def forward() -> None:
        async for message in pubsub.listen():
            if message["type"] == "message":
                data = message["data"]
                await ws.send_text(data.decode() if isinstance(data, bytes) else data)

    async def until_closed() -> None:
        while True:
            await ws.receive_text()  # raises WebSocketDisconnect once the browser leaves

    tasks = [asyncio.create_task(fn()) for fn in (keep_watching, forward, until_closed)]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await pubsub.unsubscribe(channel(instance_id))
        await pubsub.aclose()
        # Already closed if the browser is the one that left.
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await ws.close()
