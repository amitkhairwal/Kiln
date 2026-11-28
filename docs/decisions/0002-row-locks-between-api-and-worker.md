# 2. One worker row at a time, and the API backs off

## Decision

The worker takes one instance per transaction with `FOR UPDATE SKIP LOCKED`, so several workers can
run without picking the same one. API actions on an instance take the row with `NOWAIT` and answer
`409 busy` if the worker has it.

## Considered

- A job queue (Celery, as the original sketch had). The database already holds the work, as rows in
  a transitional status, so a queue would be a second copy of it that can drift from the first.
  Losing a queue message would strand an instance in `provisioning` with nothing to notice.
- Making the API wait for the lock. A request that waits behind a slow `docker run` times out in a
  way the user cannot explain. A fast 409 is honest and easy to retry.

## Costs

A 409 under contention is visible to callers, including the dashboard, which shows the error and leaves the retry to the user.

## How it was checked

A test starts two instances at once and requires them to settle in under 0.9 s, which only holds if
the workers do not wait on each other. It failed at 1.09 s with `skip_locked` removed.
