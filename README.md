# kiln

A small self-service compute API in the spirit of Linode. You sign up, pick a plan, and launch an
instance. A real Docker container starts behind it, with its own CPU and memory limits, a private
network per user, and a port you can open. A React dashboard sits on top, with hourly billing and
live CPU and memory.

![Instances](docs/screenshots/instances.png)

- **Auth.** JWT for the dashboard and API keys for scripts. Keys are stored as hashes and shown once.
  Login and signup are rate limited per address, everything else per user.
- **Instances.** Create, start, stop, delete. Each change is a validated state transition, recorded
  in an append-only event log.
- **Self-healing.** A worker keeps containers matching what was asked for. Kill one with
  `docker kill` and it is back in about four seconds.
- **Safe under concurrency.** The instance limit and `Idempotency-Key` handling hold when requests
  arrive at the same moment, and tests fail if the locking is removed.
- **Billing.** Worked out from the event log. Only running time counts, rounded up to whole hours,
  with a monthly cap per plan.
- **Live stats.** CPU and memory over a WebSocket, sampled only while someone is watching.

## How it fits together

```
browser --> web (nginx) --/api--> api (FastAPI) --> db (Postgres)
                                    |                  ^
                                    v                  |
                                  redis <-------- worker --> docker.sock --> instance containers
```

The API records what you asked for and never touches Docker. The worker reads that from Postgres
and makes it true, so a restart of either loses nothing. Redis holds the rate limit counters and
carries live stats from the worker to the API. The reasoning behind the main choices is in
[docs/decisions](docs/decisions).

## Running it

```
docker compose up --build
```

Then open http://localhost:8080. The same address serves the API under `/api`, for example
`curl localhost:8080/api/plans`.

Five services: `db` (Postgres), `redis`, `api`, `worker`, and `web` (nginx, serving the React app
and proxying `/api`). Only the worker can reach `docker.sock`. The API never starts containers
itself, it records what you asked for and the worker makes it true. The API is not published on
the host, because it takes the client address from `X-Forwarded-For` for rate limiting and only
the proxy should be able to set that.

## Working on the code

```
docker compose up -d db redis
cd backend && uv sync && uv run alembic upgrade head
JWT_SECRET=dev-secret-that-is-long-enough-for-hs256 uv run uvicorn kiln.main:app --reload
uv run python -m kiln.worker        # in another terminal, needs Docker
cd frontend && npm install && npm run dev
```

The dev server on :5173 proxies `/api` to the API on :8000, so there is no CORS to set up.

## How an instance moves

`POST /instances` returns right away with status `provisioning`. The worker then creates the
container and moves it to `running`. Start, stop and delete work the same way: the API sets a
transitional status (`booting`, `shutting_down`, `deleting`) and the worker finishes the job.
Every change is checked against the table in `backend/kiln/states.py` and recorded in
`GET /instances/{id}/events`.

The worker also looks at running and stopped instances every few seconds. If a container was
killed or removed outside kiln, it restarts or recreates it.

## Billing

`GET /usage?month=2026-11` returns what each instance cost in a month. It is worked out from an
instance's event history when asked for, not counted while the instance runs, so there is no
billing job that can fall behind or miss a restart. The rules are in `backend/kiln/billing.py`:

- Only time spent `running` is billed. Provisioning, booting, stopped and failed are free.
- An instance's running time for the month is rounded up to whole hours, once. Any running time
  is a started hour. Rounding every run on its own would charge ten hours for ten short restarts.
- The result is limited to the plan's monthly cap.
- Months are calendar months in UTC, and a run across midnight on the 1st is split between them.
- Money is whole micro-dollars (1,000,000 to the dollar), so there are no floats anywhere in it.

Known limit: it reads timestamps the database wrote when each event was saved, so a worker that
was down for an hour with an instance already running still bills that hour as running.

![Usage](docs/screenshots/usage.png)

## Live stats

The instance page shows CPU and memory as they change. The browser opens a WebSocket to
`/instances/{id}/stats` and sends its token as the first message (a header cannot be set on a
browser WebSocket, and a token in the URL ends up in server logs). Samples flow like this:

1. While the socket is open the API keeps a Redis key `stats:watch:<id>` alive, with a 15 second
   expiry that it renews every 5.
2. The worker looks for those keys every two seconds, asks Docker for stats of only those
   containers, and publishes each result on the channel `stats:<id>`.
3. The API forwards what arrives on that channel to the browser.

Docker takes about a second to produce one sample, so sampling every running instance all the
time would cost a lot to feed screens nobody has open. Closing the page lets the key expire and the
sampling stops. CPU is shown as a share of the instance's own limit, and memory leaves out page
cache the way `docker stats` does. The socket is refused with close code 4401 (bad token), 4404 (no
such instance, or not yours) or 4429 (rate limited), and the page does not retry on those.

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

## Benchmarks

Measured with `bench/bench.py` against `docker compose up` on a Windows laptop with Docker
Desktop. One worker, default settings except the raised rate limit the script needs.

| What | Result |
|------|--------|
| Create to running, one at a time (15 runs) | p50 2.9 s, p95 6.7 s |
| Five created at once | first running after 5.8 s, last after 14.3 s |
| `docker kill` on a running instance, 10 kills | container back at p50 4.1 s, API says running at p50 4.1 s |
| 50 creates at the same moment, limit 5 | 5 created, 45 refused with 403 |
| 20 identical requests, one `Idempotency-Key` | 1 instance created, 19 replays |

The worker handles one instance at a time, so five at once queue behind each other. Recovery is
bounded by design, not by Docker: a running instance is compared with its container at most every
5 seconds and the worker polls every second. These numbers move between runs. An earlier partial
run on the same machine gave p50 2.3 s and p95 4.5 s for the one-at-a-time case, so read them as a
range, not a promise. The script and what each step does are in [bench](bench).

## Design notes

The reasoning behind the main choices, with what was considered and rejected, is in [docs/decisions](docs/decisions).
