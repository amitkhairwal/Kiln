"""Errors and pagination in the same shape as the Linode v4 API."""

from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException as StarletteHTTPException


def api_error(
    status: int, reason: str, field: str | None = None, headers: dict[str, str] | None = None
) -> HTTPException:
    item = {"reason": reason} if field is None else {"reason": reason, "field": field}
    return HTTPException(status, detail={"errors": [item]}, headers=headers)


def install_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        body: Any = exc.detail
        if not (isinstance(body, dict) and "errors" in body):
            body = {"errors": [{"reason": str(exc.detail)}]}
        return JSONResponse(body, status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"reason": e["msg"], "field": ".".join(str(p) for p in e["loc"][1:])}
            for e in exc.errors()
        ]
        return JSONResponse({"errors": errors}, status_code=422)


class Page[T](BaseModel):
    data: list[T]
    page: int
    pages: int
    results: int


async def paginate(
    session: AsyncSession, query: Select[Any], page: int, page_size: int
) -> dict[str, Any]:
    total = await session.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    total = total or 0
    rows = await session.scalars(query.limit(page_size).offset((page - 1) * page_size))
    return {
        "data": list(rows),
        "page": page,
        "pages": max(1, -(-total // page_size)),
        "results": total,
    }
