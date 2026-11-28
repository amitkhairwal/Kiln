# 3. Quota and idempotency share one lock

## Decision

Creating an instance first locks the user's row (`FOR NO KEY UPDATE`). Under that lock it looks up the
`Idempotency-Key`, counts the user's instances against `MAX_INSTANCES_PER_USER`, and inserts.

## Why

Both checks read something and then write based on it. Without a lock, fifty parallel requests all
see four instances and all create a fifth. Likewise two requests with the same key can both miss the
lookup and both create. Locking the user serialises these per user and leaves other users alone.

## Considered

- A unique index for idempotency alone. It stops the duplicate but gives the loser an error, not
  the first request's response.
- A counter column. It needs the same lock to be correct, and adds a number that can drift.
- `SERIALIZABLE` isolation. It also works, but retries on conflict move into the application.

## Behaviour

A replayed key returns the stored response with `Idempotent-Replayed: true`. The same key with a
different body is a 422. Keys expire after 24 hours.

## How it was checked

Removing the lock fails the 50-parallel quota test and the 20-parallel idempotency test.
