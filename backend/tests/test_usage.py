from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient

from kiln.api.usage import utc_now
from kiln.driver import Driver
from kiln.main import app
from kiln.models import Instance, InstanceEvent
from tests.conftest import Sessions
from tests.fake_driver import FakeDriver

pytestmark = pytest.mark.anyio

Login = Callable[[str], Awaitable[dict[str, str]]]
Settle = Callable[[Driver], Awaitable[int]]
Event = tuple[str, datetime]


def t(month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0) -> datetime:
    year = 2026 + (month > 12)
    return datetime(year, (month - 1) % 12 + 1, day, hour, minute, second, tzinfo=UTC)


def clock(now: datetime) -> None:
    app.dependency_overrides[utc_now] = lambda: now


async def seed(
    sessions: Sessions,
    user_id: int,
    label: str,
    events: list[Event],
    plan_id: str = "kiln-nano",
    deleted_at: datetime | None = None,
) -> int:
    """Write an instance and its history with the exact timestamps given."""
    async with sessions() as s, s.begin():
        inst = Instance(
            user_id=user_id, label=label, plan_id=plan_id, image="nginx",
            status="deleted" if deleted_at else events[-1][0], deleted_at=deleted_at,
        )  # fmt: skip
        s.add(inst)
        await s.flush()
        s.add_all(
            InstanceEvent(instance_id=inst.id, to_status=status, created_at=at)
            for status, at in events
        )
        return inst.id


async def usage(client: AsyncClient, headers: dict[str, str], month: str | None = None) -> dict:  # type: ignore[type-arg]
    r = await client.get("/usage", params={"month": month} if month else {}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


async def test_needs_auth(client: AsyncClient) -> None:
    assert (await client.get("/usage")).status_code == 401


@pytest.mark.parametrize("month", ["2026-13", "2026-00", "nov", "2026-1", "26-11"])
async def test_rejects_a_bad_month(client: AsyncClient, login: Login, month: str) -> None:
    headers = await login("a@example.com")
    r = await client.get("/usage", params={"month": month}, headers=headers)
    assert r.status_code == 422
    assert r.json()["errors"][0]["field"] == "month"


async def test_adds_up_each_instance_and_the_total(
    client: AsyncClient, login: Login, sessions: Sessions
) -> None:
    headers = await login("a@example.com")
    await seed(sessions, 1, "web-1", [
        ("provisioning", t(11, 2, 9)), ("running", t(11, 2, 9, 1)), ("stopped", t(11, 2, 11, 31)),
    ])  # fmt: skip
    await seed(sessions, 1, "db-1", [("running", t(11, 10, 12))], plan_id="kiln-small")
    clock(t(11, 10, 14, 30, 10))

    body = await usage(client, headers, "2026-11")

    web, db = body["instances"]
    assert (web["label"], web["running_seconds"], web["billable_hours"]) == ("web-1", 9_000, 3)
    assert web["amount_micro_usd"] == 3 * 7_500  # nano
    # Still running, so it is billed up to the clock and no further.
    assert (db["label"], db["running_seconds"], db["billable_hours"]) == ("db-1", 9_010, 3)
    assert db["amount_micro_usd"] == 3 * 15_000  # small
    assert body["total_micro_usd"] == 22_500 + 45_000
    assert body["month"] == "2026-11"


async def test_with_no_month_it_is_the_current_one(
    client: AsyncClient, login: Login, sessions: Sessions
) -> None:
    headers = await login("a@example.com")
    await seed(sessions, 1, "web-1", [("running", t(11, 5)), ("stopped", t(11, 5, 1))])
    await seed(sessions, 1, "old", [("running", t(10, 5)), ("stopped", t(10, 5, 1))])
    clock(t(11, 20))

    body = await usage(client, headers)

    assert body["month"] == "2026-11"
    assert [line["label"] for line in body["instances"]] == ["web-1"]


async def test_time_not_running_is_free(
    client: AsyncClient, login: Login, sessions: Sessions
) -> None:
    headers = await login("a@example.com")
    await seed(sessions, 1, "web-1", [
        ("provisioning", t(11, 1)), ("running", t(11, 1, 0, 1)),
        ("shutting_down", t(11, 1, 1, 1)), ("stopped", t(11, 1, 1, 2)),  # stopped for days
        ("booting", t(11, 20)), ("running", t(11, 20, 0, 1)), ("failed", t(11, 20, 0, 31)),
    ])  # fmt: skip
    clock(t(11, 30))

    line = (await usage(client, headers, "2026-11"))["instances"][0]

    assert line["running_seconds"] == 3_600 + 30 * 60
    assert line["billable_hours"] == 2


async def test_a_run_over_the_month_boundary_is_billed_in_both_months(
    client: AsyncClient, login: Login, sessions: Sessions
) -> None:
    headers = await login("a@example.com")
    await seed(sessions, 1, "web-1", [("running", t(11, 30, 22))])
    clock(t(12, 2, 1))

    nov = (await usage(client, headers, "2026-11"))["instances"][0]
    dec = (await usage(client, headers, "2026-12"))["instances"][0]

    assert (nov["running_seconds"], nov["billable_hours"]) == (2 * 3600, 2)
    assert (dec["running_seconds"], dec["billable_hours"]) == (25 * 3600, 25)


async def test_a_deleted_instance_is_billed_for_the_months_it_ran_in_only(
    client: AsyncClient, login: Login, sessions: Sessions
) -> None:
    headers = await login("a@example.com")
    await seed(
        sessions, 1, "gone", [("running", t(11, 1)), ("deleting", t(11, 5)), ("deleted", t(11, 5))],
        deleted_at=t(11, 5),
    )  # fmt: skip
    clock(t(12, 15))

    nov = await usage(client, headers, "2026-11")
    dec = await usage(client, headers, "2026-12")

    assert [(line["label"], line["billable_hours"]) for line in nov["instances"]] == [("gone", 96)]
    assert dec["instances"] == [] and dec["total_micro_usd"] == 0


async def test_the_monthly_cap_applies_per_instance(
    client: AsyncClient, login: Login, sessions: Sessions
) -> None:
    headers = await login("a@example.com")
    await seed(sessions, 1, "busy", [("running", t(11, 1))])  # all of November
    clock(t(12, 1))

    line = (await usage(client, headers, "2026-11"))["instances"][0]

    assert line["billable_hours"] == 720  # 30 days
    assert line["amount_micro_usd"] == 5_000_000  # not 720 * 7,500 = 5,400,000
    assert line["capped"] is True


async def test_you_only_see_your_own_usage(
    client: AsyncClient, login: Login, sessions: Sessions
) -> None:
    alice = await login("alice@example.com")
    bob = await login("bob@example.com")
    await seed(sessions, 1, "alices", [("running", t(11, 1)), ("stopped", t(11, 1, 5))])
    clock(t(11, 30))

    assert len((await usage(client, alice))["instances"]) == 1
    assert (await usage(client, bob))["instances"] == []


async def test_real_events_from_the_worker_are_billed(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle
) -> None:
    headers = await login("a@example.com")
    body = {"label": "web-1", "plan_id": "kiln-nano", "image": "nginx"}
    iid = (await client.post("/instances", json=body, headers=headers)).json()["id"]
    await settle(driver)
    await client.post(f"/instances/{iid}/stop", headers=headers)
    await settle(driver)
    # The clock is the real one here, and the test took a second or two, so one hour is billed.

    line = (await usage(client, headers))["instances"][0]

    assert line["instance_id"] == iid
    assert line["running_seconds"] < 60
    assert (line["billable_hours"], line["amount_micro_usd"]) == (1, 7_500)
