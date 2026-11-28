# kiln

A small self-service compute API. You pick a plan, launch an instance, and a real Docker
container runs behind it. Work in progress.

## Running it

```
docker compose up --build
curl localhost:8000/plans
```

Four services: `db` (Postgres), `redis`, `api`, and `worker`. Only the worker can reach `docker.sock`.
The API never starts containers itself, it records what you asked for and the worker makes it
true.

## How an instance moves

`POST /instances` returns right away with status `provisioning`. The worker then creates the
container and moves it to `running`. Start, stop and delete work the same way: the API sets a
transitional status (`booting`, `shutting_down`, `deleting`) and the worker finishes the job.
Every change is checked against the table in `backend/kiln/states.py` and recorded in
`GET /instances/{id}/events`.

The worker also looks at running and stopped instances every few seconds. If a container was
killed or removed outside kiln, it restarts or recreates it.

## Networking

Each user gets one Docker bridge network, `kiln-u<user id>`, created when they launch their first
instance. Docker does not route between bridge networks, so one user's instances cannot reach
another's, by name or by address. Inside a user's network an instance answers to its label, so
`web-1` can call `http://db-1:8080`. `tests/test_docker.py` checks both directions on a real
daemon.

Every instance also publishes its port on the host. Docker picks the port and picks a new one
each time the container starts, so the API reports the current one as `port` (null while the
instance is not running) and the worker keeps it up to date. Ports bind to 127.0.0.1; set
`PUBLISH_HOST=0.0.0.0` on the worker to open them to the network.

Known limits: networks are never removed (`docker network prune` clears empty ones), and Docker's
default address pool only has room for roughly 30 networks, so a server with many users needs
`default-address-pools` set in the daemon config.

## Limits and retries

- **Instance limit.** A user can hold 5 instances. The check and the insert happen while the
  user's row is locked, so parallel requests cannot slip past it. A test fires 50 at once.
- **Idempotency-Key.** Send the header on `POST /instances` and a retry returns the first answer
  (marked `Idempotent-Replayed: true`) instead of creating a second instance. The same key with
  a different body is a 422. Keys are remembered for 24 hours.
- **Rate limits.** Token buckets in Redis: 30 requests burst then 1 per second per user, and 5
  logins or signups burst then 5 a minute per address. A refused request gets a 429 with
  `Retry-After`. If Redis is down the limiter lets requests through and logs a warning, which
  keeps the API up but means login is not throttled during the outage.

## Tests

Tests run against a real Postgres. Point `DATABASE_URL` at one (compose exposes it on 5432):

```
docker compose up -d db
cd backend
export JWT_SECRET=$(openssl rand -hex 32)   # the app refuses to start without it
uv sync
uv run alembic upgrade head
uv run pytest
```

Most tests use an in-memory stand-in for Docker. `tests/test_docker.py` uses the real daemon and
is skipped when there is none, so run the suite once on a machine with Docker. The rate limiter
tests use fakeredis, and one more runs the Lua script on a real Redis when `REDIS_TEST_URL` is set
(CI does this).
