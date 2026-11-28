import os

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://kiln:kiln@localhost:5432/kiln")
JWT_SECRET = os.environ.get("JWT_SECRET", "")
JWT_TTL_SECONDS = 3600

# How long the worker sleeps when there is nothing to do.
POLL_SECONDS = 1.0
# A running or stopped instance is compared with Docker at most this often.
DRIFT_SECONDS = 5.0
