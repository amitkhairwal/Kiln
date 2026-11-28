import os

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://kiln:kiln@localhost:5432/kiln")
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
JWT_SECRET = os.environ.get("JWT_SECRET", "")
JWT_TTL_SECONDS = 3600

# Which host address instance ports are published on. Loopback keeps them private to the machine;
# use 0.0.0.0 on a server where people should reach their instances.
PUBLISH_HOST = os.environ.get("PUBLISH_HOST", "127.0.0.1")

# How long the worker sleeps when there is nothing to do.
POLL_SECONDS = 1.0
# A running or stopped instance is compared with Docker at most this often.
DRIFT_SECONDS = 5.0

# Instances a user can have at once. One that is still being deleted counts until it is gone.
MAX_INSTANCES_PER_USER = 5
# A repeated Idempotency-Key within this window replays the first answer.
IDEMPOTENCY_TTL_SECONDS = 24 * 3600

# Token buckets as (burst size, tokens refilled per second).
# Raised only by the benchmark, whose polling would otherwise be throttled.
USER_RATE = (
    int(os.environ.get("USER_RATE_BURST", "30")),
    float(os.environ.get("USER_RATE_PER_SECOND", "1.0")),
)  # every authenticated request, per user
AUTH_RATE = (5, 5 / 60)  # signup and login, per client address: 5 at once, then 5 a minute
