from datetime import UTC, datetime
from itertools import groupby
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import or_, select

from kiln.api.auth import CurrentUser
from kiln.billing import charge, month_window, running_time
from kiln.db import SessionDep
from kiln.models import Instance, InstanceEvent, Plan

router = APIRouter()


def utc_now() -> datetime:
    return datetime.now(UTC)


# A dependency, so tests can say what time it is.
NowDep = Annotated[datetime, Depends(utc_now)]


class UsageLine(BaseModel):
    instance_id: int
    label: str
    plan_id: str
    running_seconds: int
    billable_hours: int
    amount_micro_usd: int
    capped: bool


class UsageOut(BaseModel):
    month: str
    period_start: datetime
    period_end: datetime
    instances: list[UsageLine]
    total_micro_usd: int


@router.get("/usage", response_model=UsageOut)
async def usage(
    user: CurrentUser,
    session: SessionDep,
    now: NowDep,
    month: Annotated[str | None, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")] = None,
) -> UsageOut:
    start, end = month_window(month, now)
    # For the current month the bill so far, so nothing is counted that has not happened yet.
    until = min(now, end)

    rows = await session.execute(
        select(
            Instance.id,
            Instance.label,
            Instance.plan_id,
            InstanceEvent.to_status,
            InstanceEvent.created_at,
        )
        .join(InstanceEvent, InstanceEvent.instance_id == Instance.id)
        .where(
            Instance.user_id == user.id,
            InstanceEvent.created_at < end,
            # An instance deleted before this month cannot have run in it.
            or_(Instance.deleted_at.is_(None), Instance.deleted_at >= start),
        )
        .order_by(Instance.id, InstanceEvent.id)
    )
    plans = {p.id: p for p in await session.scalars(select(Plan))}

    lines = []
    for (iid, label, plan_id), events in groupby(rows, key=lambda r: (r[0], r[1], r[2])):
        running = running_time(((r[3], r[4]) for r in events), start, until)
        if not running:
            continue
        plan = plans[plan_id]
        bill = charge(running, plan.hourly_micro_usd, plan.monthly_cap_micro_usd)
        lines.append(
            UsageLine(
                instance_id=iid,
                label=label,
                plan_id=plan_id,
                running_seconds=int(running.total_seconds()),
                billable_hours=bill.billable_hours,
                amount_micro_usd=bill.amount_micro_usd,
                capped=bill.capped,
            )
        )

    return UsageOut(
        month=start.strftime("%Y-%m"),
        period_start=start,
        period_end=end,
        instances=lines,
        total_micro_usd=sum(line.amount_micro_usd for line in lines),
    )
