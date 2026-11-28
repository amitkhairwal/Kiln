import os

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://kiln:kiln@localhost:5432/kiln")
JWT_SECRET = os.environ.get("JWT_SECRET", "")
JWT_TTL_SECONDS = 3600
