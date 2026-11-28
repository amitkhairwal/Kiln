# kiln

A small self-service compute API. You pick a plan, launch an instance, and a real Docker
container runs behind it. Work in progress.

## Running it

```
docker compose up --build
curl localhost:8000/healthz
```

## Tests

Tests run against a real Postgres. Point `DATABASE_URL` at one (compose exposes it on 5432):

```
cd backend
export JWT_SECRET=$(openssl rand -hex 32)   # the app refuses to start without it
uv sync
uv run alembic upgrade head
uv run pytest
```
