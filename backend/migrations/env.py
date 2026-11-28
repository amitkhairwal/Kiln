import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection

import kiln.models  # noqa: F401  (registers the tables on Base.metadata)
from kiln.db import Base, engine

if context.config.config_file_name:
    fileConfig(context.config.config_file_name)


def run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def main() -> None:
    async with engine.connect() as connection:
        await connection.run_sync(run)
    await engine.dispose()


asyncio.run(main())
