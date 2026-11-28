from fastapi import FastAPI
from sqlalchemy import text

from kiln.api import auth, instances, plans, stream, usage
from kiln.config import JWT_SECRET
from kiln.db import SessionDep
from kiln.errors import install_handlers

if not JWT_SECRET:
    raise RuntimeError("JWT_SECRET must be set")

app = FastAPI(title="kiln")
install_handlers(app)
app.include_router(auth.router)
app.include_router(plans.router)
app.include_router(instances.router)
app.include_router(usage.router)
app.include_router(stream.router)


@app.get("/healthz")
async def healthz(session: SessionDep) -> dict[str, str]:
    # Touch the database so a broken connection shows up here, not on the first real request.
    await session.execute(text("select 1"))
    return {"status": "ok"}
