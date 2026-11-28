# kiln

A small self-service compute API. You pick a plan, launch an instance, and a real Docker
container runs behind it. Work in progress.

## Running it

```
docker compose up --build
curl localhost:8000/plans
```

Three services: `db` (Postgres), `api`, and `worker`. Only the worker can reach `docker.sock`.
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
is skipped when there is none, so run the suite once on a machine with Docker.
