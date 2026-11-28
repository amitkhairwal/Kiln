from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from kiln.db import SessionDep
from kiln.errors import Page, paginate
from kiln.models import Plan

router = APIRouter()


class PlanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    label: str
    cpu_millis: int
    memory_mb: int
    hourly_micro_usd: int
    monthly_cap_micro_usd: int


# Public on purpose: you need to see the catalog before you sign up.
@router.get("/plans", response_model=Page[PlanOut])
async def list_plans(
    session: SessionDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, object]:
    return await paginate(session, select(Plan).order_by(Plan.hourly_micro_usd), page, page_size)
