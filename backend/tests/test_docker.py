"""Runs against a real Docker daemon, and is skipped when there isn't one.

These are the tests the fake driver cannot stand in for: that the limits really end up on the
container, that networks keep users apart, and that the whole create / kill / recover / delete
flow works against Docker itself. Run them on the machine that has Docker, not in a container,
because they reach published ports on 127.0.0.1.
"""

import contextlib
import time
import urllib.request
from collections.abc import AsyncIterator, Awaitable, Callable

import docker
import pytest
from docker.errors import DockerException
from httpx import AsyncClient

from kiln.driver import DockerDriver, Driver, Spec, container_name, network_name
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
INSTANCES = (987_001, 987_002, 987_003)
USERS = (9_101, 9_102)


def spec(
    instance_id: int, user_id: int = USERS[0], label: str = "web", image: str = "whoami"
) -> Spec:
    return Spec(instance_id, user_id, label, image, cpu_millis=500, memory_mb=256)


def wait_until(check: Callable[[], bool], seconds: float = 20) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.5)
    return False


def fetch_from_inside(instance_id: int, url: str) -> int:
    """Exit code of wget run inside the container: 0 means the URL answered."""
    c = docker.from_env().containers.get(container_name(instance_id))
    return int(c.exec_run(["wget", "-qO-", "-T", "3", url]).exit_code)


@pytest.fixture
async def real() -> AsyncIterator[DockerDriver]:
    drv = DockerDriver()

    def clean() -> None:
        for iid in INSTANCES:
            drv.remove(iid)
        for user in USERS:
            with contextlib.suppress(DockerException):
                drv.client.networks.get(network_name(user)).remove()

    clean()
    yield drv
    clean()


@needs_docker
async def test_limits_and_network_are_applied_to_the_container(real: DockerDriver) -> None:
    real.create_and_start(spec(INSTANCES[0], label="web"))

    c = docker.from_env().containers.get(container_name(INSTANCES[0]))
    host = c.attrs["HostConfig"]
    assert host["NanoCpus"] == 500_000_000
    assert host["Memory"] == 256 * 1024 * 1024
    assert host["MemorySwap"] == host["Memory"]
    assert host["PidsLimit"] == 128
    assert host["CapDrop"] == ["ALL"]
    assert "no-new-privileges" in host["SecurityOpt"]
    assert not host["Privileged"]
    assert c.labels["kiln.instance"] == str(INSTANCES[0])

    networks = c.attrs["NetworkSettings"]["Networks"]
    assert list(networks) == [network_name(USERS[0])]  # on its user's network and nowhere else
    assert "web" in networks[network_name(USERS[0])]["Aliases"]


@needs_docker
async def test_driver_lifecycle_and_port(real: DockerDriver) -> None:
    assert real.inspect(INSTANCES[0]) is None
    made = real.create_and_start(spec(INSTANCES[0]))
    assert made.running and made.host_port is not None

    real.stop(INSTANCES[0])
    seen = real.inspect(INSTANCES[0])
    assert seen is not None and not seen.running and seen.host_port is None

    started = real.start(INSTANCES[0])
    assert started.running and started.host_port is not None
    assert real.inspect(INSTANCES[0]) == started

    real.remove(INSTANCES[0])
    assert real.inspect(INSTANCES[0]) is None
    real.remove(INSTANCES[0])  # removing what is already gone is fine


@needs_docker
async def test_stats_of_a_running_container_and_of_one_that_is_not(real: DockerDriver) -> None:
    assert real.stats(INSTANCES[0]) is None  # no container at all

    real.create_and_start(spec(INSTANCES[0]))
    stats = real.stats(INSTANCES[0])
    assert stats is not None
    assert 0 <= stats.cpu_percent <= 100
    assert 0 < stats.memory_bytes < stats.memory_limit_bytes
    assert stats.memory_limit_bytes == 256 * 1024 * 1024  # the plan's limit, not the host's

    real.stop(INSTANCES[0])
    assert real.stats(INSTANCES[0]) is None


@needs_docker
async def test_the_published_port_reaches_the_instance(real: DockerDriver) -> None:
    made = real.create_and_start(spec(INSTANCES[0], image="nginx"))

    def answers() -> bool:
        try:
            url = f"http://127.0.0.1:{made.host_port}/"
            return bool(urllib.request.urlopen(url, timeout=2).status == 200)
        except OSError:
            return False

    assert wait_until(answers)


@needs_docker
async def test_users_are_kept_apart_and_a_users_own_instances_can_talk(
    real: DockerDriver,
) -> None:
    mine, theirs = USERS
    real.create_and_start(spec(INSTANCES[0], mine, "app", "nginx"))
    real.create_and_start(spec(INSTANCES[1], mine, "db", "nginx"))
    real.create_and_start(spec(INSTANCES[2], theirs, "app", "nginx"))

    # Same user: reachable by label. Nginx needs a moment before it answers.
    assert wait_until(lambda: fetch_from_inside(INSTANCES[0], "http://db:8080/") == 0)

    # Another user's instance, by name and by address, gets nowhere.
    db = docker.from_env().containers.get(container_name(INSTANCES[1]))
    db_ip = db.attrs["NetworkSettings"]["Networks"][network_name(mine)]["IPAddress"]
    assert fetch_from_inside(INSTANCES[2], "http://db:8080/") != 0
    assert fetch_from_inside(INSTANCES[2], f"http://{db_ip}:8080/") != 0

    # Control: the same tool does work inside its own container, so the failures above are the
    # network and not a broken wget.
    assert fetch_from_inside(INSTANCES[2], "http://127.0.0.1:8080/") == 0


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
        first = (await client.get(url, headers=headers)).json()
        assert first["status"] == "running" and first["port"] is not None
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
        again = (await client.get(url, headers=headers)).json()
        assert again["status"] == "running" and again["port"] == seen.host_port

        await client.post(f"{url}/stop", headers=headers)
        await settle(drv)
        seen = drv.inspect(iid)
        assert seen is not None and not seen.running
        assert (await client.get(url, headers=headers)).json()["port"] is None
    finally:
        await client.delete(url, headers=headers)
        await settle(drv)
        drv.remove(iid)
        with contextlib.suppress(DockerException):
            drv.client.networks.get(network_name(1)).remove()
    assert drv.inspect(iid) is None
