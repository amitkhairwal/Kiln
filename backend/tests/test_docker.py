"""Runs against a real Docker daemon, and is skipped when there isn't one.

These are the tests the fake driver cannot stand in for: that the limits really end up on the
container, and that the whole create / stop / start / delete flow works against Docker itself.
"""

from collections.abc import AsyncIterator, Awaitable, Callable

import docker
import pytest
from httpx import AsyncClient

from kiln.driver import DockerDriver, Driver, Spec, container_name
from kiln.reconciler import reconcile_one
from tests.conftest import Sessions

pytestmark = [pytest.mark.docker, pytest.mark.anyio]

Login = Callable[[str], Awaitable[dict[str, str]]]
Settle = Callable[[Driver], Awaitable[int]]


def docker_available() -> bool:
    try:
        docker.from_env().ping()
    except Exception:
        return False
    return True


needs_docker = pytest.mark.skipif(not docker_available(), reason="no docker daemon")

# Far from any id the database hands out, so a leftover container can't collide with a real run.
TEST_ID = 987_001


@pytest.fixture
async def real() -> AsyncIterator[DockerDriver]:
    drv = DockerDriver()
    drv.remove(TEST_ID)
    yield drv
    drv.remove(TEST_ID)


@needs_docker
async def test_limits_are_applied_to_the_container(real: DockerDriver) -> None:
    real.create_and_start(Spec(TEST_ID, user_id=1, image="whoami", cpu_millis=500, memory_mb=256))

    c = docker.from_env().containers.get(container_name(TEST_ID))
    host = c.attrs["HostConfig"]
    assert host["NanoCpus"] == 500_000_000
    assert host["Memory"] == 256 * 1024 * 1024
    assert host["MemorySwap"] == host["Memory"]
    assert host["PidsLimit"] == 128
    assert host["CapDrop"] == ["ALL"]
    assert "no-new-privileges" in host["SecurityOpt"]
    assert not host["Privileged"]
    assert c.labels["kiln.instance"] == str(TEST_ID)


@needs_docker
async def test_driver_lifecycle(real: DockerDriver) -> None:
    assert real.inspect(TEST_ID) is None
    real.create_and_start(Spec(TEST_ID, 1, "whoami", 500, 256))
    seen = real.inspect(TEST_ID)
    assert seen is not None and seen.running

    real.stop(TEST_ID)
    seen = real.inspect(TEST_ID)
    assert seen is not None and not seen.running

    real.start(TEST_ID)
    seen = real.inspect(TEST_ID)
    assert seen is not None and seen.running

    real.remove(TEST_ID)
    assert real.inspect(TEST_ID) is None
    real.remove(TEST_ID)  # removing what is already gone is fine


@needs_docker
async def test_whole_flow_and_recovery_from_a_kill(
    client: AsyncClient, login: Login, settle: Settle, sessions: Sessions
) -> None:
    drv = DockerDriver()
    headers = await login("a@example.com")
    body = {"label": "web-1", "plan_id": "kiln-nano", "image": "whoami"}
    iid = (await client.post("/instances", json=body, headers=headers)).json()["id"]
    url = f"/instances/{iid}"
    try:
        await settle(drv)
        assert (await client.get(url, headers=headers)).json()["status"] == "running"
        seen = drv.inspect(iid)
        assert seen is not None and seen.running

        # Kill the container the way an operator or the OOM killer would.
        docker.from_env().containers.get(container_name(iid)).kill()
        seen = drv.inspect(iid)
        assert seen is not None and not seen.running

        assert await reconcile_one(sessions, drv, drift_seconds=0)  # the drift check notices
        await settle(drv)
        seen = drv.inspect(iid)
        assert seen is not None and seen.running
        assert (await client.get(url, headers=headers)).json()["status"] == "running"

        await client.post(f"{url}/stop", headers=headers)
        await settle(drv)
        seen = drv.inspect(iid)
        assert seen is not None and not seen.running
    finally:
        await client.delete(url, headers=headers)
        await settle(drv)
        drv.remove(iid)
    assert drv.inspect(iid) is None
