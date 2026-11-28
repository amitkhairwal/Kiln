import json
from typing import Any

import fakeredis
import pytest

from kiln.driver import Observed, Stats, parse_stats
from kiln.stats import channel, publish_tick, watch_key, watched_instances
from tests.fake_driver import FakeDriver

pytestmark = pytest.mark.anyio

MB = 1024 * 1024


def docker_sample(
    cpu_ns: int = 50_000_000,
    system_ns: int = 2_000_000_000,
    online: int | None = 4,
    usage: int = 100 * MB,
    memory_stats: dict[str, int] | None = None,
    limit: int = 256 * MB,
) -> dict[str, Any]:
    """The shape of Docker's stats JSON: running totals now and at the previous sample."""
    cpu: dict[str, Any] = {
        "cpu_usage": {"total_usage": 1_000_000_000 + cpu_ns},
        "system_cpu_usage": 10_000_000_000 + system_ns,
    }
    if online is not None:
        cpu["online_cpus"] = online
    return {
        "cpu_stats": cpu,
        "precpu_stats": {
            "cpu_usage": {"total_usage": 1_000_000_000},
            "system_cpu_usage": 10_000_000_000,
        },
        "memory_stats": {"usage": usage, "limit": limit, "stats": memory_stats or {}},
    }


class TestParseStats:
    def test_cpu_is_a_share_of_the_instances_own_limit(self) -> None:
        # 50ms of cpu in a 2s window on 4 cpus is 0.1 cores. Of a half-core limit, that is 20%.
        stats = parse_stats(docker_sample(), cpu_limit_cores=0.5)
        assert stats.cpu_percent == 20.0

    def test_the_same_use_is_a_smaller_share_of_a_bigger_limit(self) -> None:
        assert parse_stats(docker_sample(), cpu_limit_cores=2).cpu_percent == 5.0

    def test_memory_leaves_out_reclaimable_cache(self) -> None:
        stats = parse_stats(docker_sample(memory_stats={"inactive_file": 30 * MB}), 1)
        assert (stats.memory_bytes, stats.memory_limit_bytes) == (70 * MB, 256 * MB)

    def test_memory_on_cgroup_v1_uses_cache(self) -> None:
        stats = parse_stats(docker_sample(memory_stats={"cache": 40 * MB}), 1)
        assert stats.memory_bytes == 60 * MB

    def test_memory_never_goes_negative(self) -> None:
        stats = parse_stats(
            docker_sample(usage=10 * MB, memory_stats={"inactive_file": 50 * MB}), 1
        )
        assert stats.memory_bytes == 0

    def test_no_previous_sample_means_no_cpu_figure_rather_than_a_crash(self) -> None:
        assert parse_stats(docker_sample(system_ns=0), 1).cpu_percent == 0.0

    def test_idle_is_zero(self) -> None:
        assert parse_stats(docker_sample(cpu_ns=0), 1).cpu_percent == 0.0

    def test_cannot_exceed_the_limit(self) -> None:
        busy = docker_sample(cpu_ns=1_000_000_000, system_ns=2_000_000_000, online=4)  # 2 cores
        assert parse_stats(busy, cpu_limit_cores=0.5).cpu_percent == 100.0

    def test_online_cpus_can_be_missing(self) -> None:
        raw = docker_sample(online=None)
        raw["cpu_stats"]["cpu_usage"]["percpu_usage"] = [0, 0]  # older daemons list per-cpu use
        assert parse_stats(raw, cpu_limit_cores=0.5).cpu_percent == 10.0  # 2 cpus, not 4 (20%)


async def watch(redis: fakeredis.FakeAsyncRedis, *ids: int) -> None:
    for i in ids:
        await redis.set(watch_key(i), 1, ex=15)


async def listen(redis: fakeredis.FakeAsyncRedis, *ids: int) -> Any:
    pubsub = redis.pubsub()
    await pubsub.subscribe(*(channel(i) for i in ids))
    for _ in ids:
        await pubsub.get_message(timeout=1)  # the "subscribed" confirmations, not data
    return pubsub


async def next_message(pubsub: Any) -> dict[str, Any]:
    message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=2)
    assert message is not None, "nothing was published"
    return json.loads(message["data"])  # type: ignore[no-any-return]


def running(driver: FakeDriver, *ids: int) -> None:
    for i in ids:
        driver.containers[i] = Observed(f"c{i}", True, 40_000 + i)


async def test_nobody_watching_means_no_sampling(redis: fakeredis.FakeAsyncRedis) -> None:
    driver = FakeDriver()
    running(driver, 1, 2, 3)

    assert await publish_tick(redis, driver) == 0
    assert driver.stats_calls == []


async def test_only_watched_instances_are_sampled(redis: fakeredis.FakeAsyncRedis) -> None:
    driver = FakeDriver()
    running(driver, 1, 2, 3)
    await watch(redis, 2)

    assert await publish_tick(redis, driver) == 1
    assert driver.stats_calls == [2]


async def test_a_sample_is_published_for_the_instance(redis: fakeredis.FakeAsyncRedis) -> None:
    driver = FakeDriver()
    running(driver, 5)
    await watch(redis, 5)
    pubsub = await listen(redis, 5)

    await publish_tick(redis, driver)

    message = await next_message(pubsub)
    assert message["running"] is True
    assert message["cpu_percent"] == 12.5
    assert (message["memory_bytes"], message["memory_limit_bytes"]) == (64 * MB, 256 * MB)
    assert message["at"]  # when it was taken


async def test_an_instance_that_is_not_running_says_so(redis: fakeredis.FakeAsyncRedis) -> None:
    driver = FakeDriver()  # nothing running
    await watch(redis, 7)
    pubsub = await listen(redis, 7)

    await publish_tick(redis, driver)

    message = await next_message(pubsub)
    assert message["running"] is False
    assert "cpu_percent" not in message


async def test_one_failing_sample_does_not_stop_the_others(
    redis: fakeredis.FakeAsyncRedis,
) -> None:
    driver = FakeDriver()
    running(driver, 1, 2)
    driver.stats_fail = {1}
    await watch(redis, 1, 2)
    pubsub = await listen(redis, 2)

    await publish_tick(redis, driver)

    assert (await next_message(pubsub))["running"] is True


async def test_watch_keys_are_found_by_scanning(redis: fakeredis.FakeAsyncRedis) -> None:
    await watch(redis, 3, 11)
    await redis.set("rl:user:3", 1)  # other keys are ignored
    assert sorted(await watched_instances(redis)) == [3, 11]


def test_the_figures_are_plain_numbers_for_json() -> None:
    stats = Stats(12.5, 64 * MB, 256 * MB)
    assert json.dumps(stats.__dict__)
