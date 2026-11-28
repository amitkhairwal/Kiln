import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from kiln import config, security
from kiln.db import SessionDep
from kiln.errors import Page, api_error, paginate
from kiln.models import ApiKey, User
from kiln.ratelimit import RedisDep, check, limit_ip

router = APIRouter()
bearer = HTTPBearer(auto_error=False)

EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class Credentials(BaseModel):
    email: Annotated[str, Field(pattern=EMAIL, max_length=254)]
    password: Annotated[str, Field(min_length=8, max_length=128)]

    @field_validator("email")
    @classmethod
    def lowercase(cls, v: str) -> str:
        return v.strip().lower()


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = config.JWT_TTL_SECONDS


class ApiKeyIn(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=64)]


class ApiKeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    prefix: str


class ApiKeyCreated(ApiKeyOut):
    # Only ever returned from the create call.
    key: str


async def authenticate(session: AsyncSession, token: str) -> User | None:
    """The user a JWT or an API key belongs to, or None if it is not valid."""
    if token.startswith(security.KEY_PREFIX):
        return await session.scalar(
            select(User)
            .join(ApiKey, ApiKey.user_id == User.id)
            .where(ApiKey.key_hash == security.hash_api_key(token))
        )
    user_id = security.read_token(token)
    return None if user_id is None else await session.get(User, user_id)


async def current_user(
    session: SessionDep,
    redis: RedisDep,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> User:
    user = await authenticate(session, creds.credentials) if creds else None
    if user is None:
        raise api_error(
            401, "Invalid or missing credentials", headers={"WWW-Authenticate": "Bearer"}
        )
    # Here, not on each route, so no authenticated endpoint can forget it.
    await check(redis, f"rl:user:{user.id}", config.USER_RATE)
    return user


CurrentUser = Annotated[User, Depends(current_user)]


@router.post(
    "/auth/signup", status_code=201, response_model=UserOut, dependencies=[Depends(limit_ip)]
)
async def signup(body: Credentials, session: SessionDep) -> User:
    # scrypt is CPU-bound, so keep it off the event loop.
    password_hash = await asyncio.to_thread(security.hash_password, body.password)
    user = User(email=body.email, password_hash=password_hash)
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        # The unique index is the real check; looking first would race with a parallel signup.
        raise api_error(409, "An account with this email already exists", "email") from None
    return user


@router.post("/auth/login", response_model=TokenOut, dependencies=[Depends(limit_ip)])
async def login(body: Credentials, session: SessionDep) -> TokenOut:
    user = await session.scalar(select(User).where(User.email == body.email))
    stored = user.password_hash if user else security.DUMMY_HASH
    ok = await asyncio.to_thread(security.verify_password, body.password, stored)
    if user is None or not ok:
        raise api_error(401, "Incorrect email or password")
    return TokenOut(access_token=security.make_token(user.id))


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> User:
    return user


@router.post("/api-keys", status_code=201, response_model=ApiKeyCreated)
async def create_api_key(body: ApiKeyIn, user: CurrentUser, session: SessionDep) -> ApiKeyCreated:
    key = security.new_api_key()
    row = ApiKey(
        user_id=user.id,
        name=body.name,
        prefix=key[:10],
        key_hash=security.hash_api_key(key),
    )
    session.add(row)
    await session.commit()
    return ApiKeyCreated(id=row.id, name=row.name, prefix=row.prefix, key=key)


@router.get("/api-keys", response_model=Page[ApiKeyOut])
async def list_api_keys(
    user: CurrentUser,
    session: SessionDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, object]:
    query = select(ApiKey).where(ApiKey.user_id == user.id).order_by(ApiKey.id)
    return await paginate(session, query, page, page_size)


@router.delete("/api-keys/{key_id}", status_code=204)
async def delete_api_key(key_id: int, user: CurrentUser, session: SessionDep) -> Response:
    # Filtering on user_id makes someone else's key look exactly like a missing one.
    deleted = await session.scalar(
        delete(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == user.id).returning(ApiKey.id)
    )
    if deleted is None:
        raise api_error(404, "Not found")
    await session.commit()
    return Response(status_code=204)
