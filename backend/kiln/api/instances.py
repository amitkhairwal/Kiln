from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, IntegrityError

from kiln.api.auth import CurrentUser
from kiln.db import SessionDep
from kiln.driver import ImageName
from kiln.errors import Page, api_error, paginate
from kiln.models import Instance, InstanceEvent, Plan, User
from kiln.states import InvalidTransition, act

router = APIRouter()

LOCK_NOT_AVAILABLE = "55P03"


class InstanceIn(BaseModel):
    label: Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{2,31}$")]
    plan_id: str
    image: ImageName


class InstanceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    label: str
    plan_id: str
    image: str
    status: str
    failure_reason: str | None
    created_at: datetime


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    from_status: str | None
    to_status: str
    detail: str | None
    created_at: datetime


async def get_owned(
    session: SessionDep, user: User, instance_id: int, *, lock: bool = False
) -> Instance:
    """Someone else's instance, and a deleted one, look exactly like one that never existed."""
    query = select(Instance).where(
        Instance.id == instance_id, Instance.user_id == user.id, Instance.status != "deleted"
    )
    if lock:
        # NOWAIT: the worker holds this row while it talks to Docker. Fail fast, don't queue.
        query = query.with_for_update(nowait=True)
    try:
        inst = await session.scalar(query)
    except DBAPIError as e:
        if getattr(e.orig, "sqlstate", None) == LOCK_NOT_AVAILABLE:
            raise api_error(409, "Instance is busy, try again in a moment") from None
        raise
    if inst is None:
        raise api_error(404, "Not found")
    return inst


@router.post("/instances", status_code=202, response_model=InstanceOut)
async def create_instance(body: InstanceIn, user: CurrentUser, session: SessionDep) -> Instance:
    if await session.get(Plan, body.plan_id) is None:
        raise api_error(422, "Unknown plan", "plan_id")
    inst = Instance(
        user_id=user.id,
        label=body.label,
        plan_id=body.plan_id,
        image=body.image,
        status="provisioning",
    )
    session.add(inst)
    try:
        await session.flush()
    except IntegrityError:
        raise api_error(409, "You already have an instance with this label", "label") from None
    session.add(
        InstanceEvent(
            instance_id=inst.id, from_status=None, to_status="provisioning", detail="created"
        )
    )
    await session.commit()
    return inst


@router.get("/instances", response_model=Page[InstanceOut])
async def list_instances(
    user: CurrentUser,
    session: SessionDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, object]:
    query = (
        select(Instance)
        .where(Instance.user_id == user.id, Instance.status != "deleted")
        .order_by(Instance.id)
    )
    return await paginate(session, query, page, page_size)


@router.get("/instances/{instance_id}", response_model=InstanceOut)
async def get_instance(instance_id: int, user: CurrentUser, session: SessionDep) -> Instance:
    return await get_owned(session, user, instance_id)


@router.get("/instances/{instance_id}/events", response_model=Page[EventOut])
async def instance_events(
    instance_id: int,
    user: CurrentUser,
    session: SessionDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, object]:
    await get_owned(session, user, instance_id)
    query = (
        select(InstanceEvent)
        .where(InstanceEvent.instance_id == instance_id)
        .order_by(InstanceEvent.id.desc())
    )
    return await paginate(session, query, page, page_size)


async def apply(session: SessionDep, user: User, instance_id: int, action: str) -> Instance:
    inst = await get_owned(session, user, instance_id, lock=True)
    try:
        act(session, inst, action)
    except InvalidTransition as e:
        raise api_error(409, str(e)) from None
    await session.commit()
    return inst


@router.post("/instances/{instance_id}/start", status_code=202, response_model=InstanceOut)
async def start_instance(instance_id: int, user: CurrentUser, session: SessionDep) -> Instance:
    return await apply(session, user, instance_id, "start")


@router.post("/instances/{instance_id}/stop", status_code=202, response_model=InstanceOut)
async def stop_instance(instance_id: int, user: CurrentUser, session: SessionDep) -> Instance:
    return await apply(session, user, instance_id, "stop")


@router.delete("/instances/{instance_id}", status_code=202, response_model=InstanceOut)
async def delete_instance(instance_id: int, user: CurrentUser, session: SessionDep) -> Instance:
    return await apply(session, user, instance_id, "delete")
