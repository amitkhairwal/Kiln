import hashlib
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.exc import DBAPIError, IntegrityError

from kiln import config
from kiln.api.auth import CurrentUser
from kiln.db import SessionDep
from kiln.driver import ImageName
from kiln.errors import Page, api_error, paginate
from kiln.models import IdempotencyKey, Instance, InstanceEvent, Plan, User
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
    port: int | None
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
async def create_instance(
    body: InstanceIn,
    user: CurrentUser,
    session: SessionDep,
    response: Response,
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=255)] = None,
) -> Instance | dict[str, Any]:
    if await session.get(Plan, body.plan_id) is None:
        raise api_error(422, "Unknown plan", "plan_id")

    # Everything below happens while this user's row is locked, so two requests from the same
    # user run one after the other. That is what makes the quota count and the idempotency lookup
    # safe: without it, 50 parallel requests all count 0 instances and all get through.
    # NO KEY UPDATE conflicts with other writers but not with the foreign-key checks of inserts.
    await session.execute(select(User.id).where(User.id == user.id).with_for_update(key_share=True))

    request_hash = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    if idempotency_key:
        saved = await session.get(IdempotencyKey, (user.id, idempotency_key))
        if saved and datetime.now(UTC) - saved.created_at > timedelta(
            seconds=config.IDEMPOTENCY_TTL_SECONDS
        ):
            await session.execute(
                delete(IdempotencyKey).where(
                    IdempotencyKey.user_id == user.id, IdempotencyKey.key == idempotency_key
                )
            )
            saved = None
        if saved:
            if saved.request_hash != request_hash:
                raise api_error(
                    422, "This Idempotency-Key was already used with a different request"
                )
            response.headers["Idempotent-Replayed"] = "true"
            return saved.response

    live = await session.scalar(
        select(func.count())
        .select_from(Instance)
        .where(Instance.user_id == user.id, Instance.status != "deleted")
    )
    if (live or 0) >= config.MAX_INSTANCES_PER_USER:
        raise api_error(403, f"Instance limit reached ({config.MAX_INSTANCES_PER_USER})")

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
    if idempotency_key:
        session.add(
            IdempotencyKey(
                user_id=user.id,
                key=idempotency_key,
                request_hash=request_hash,
                response=InstanceOut.model_validate(inst).model_dump(mode="json"),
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
