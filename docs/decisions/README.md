# Design decisions

Short notes on choices that were not obvious, written when the choice was made. Each says what was
decided, what else was considered, and what it costs. They are meant to be argued with.

1. [Instance state lives in one status column](0001-status-column-and-event-log.md)
2. [One worker row at a time, and the API backs off](0002-row-locks-between-api-and-worker.md)
3. [Quota and idempotency share one lock](0003-per-user-lock-for-quota-and-idempotency.md)
4. [Billing is computed from events, not counted](0004-billing-from-events.md)
5. [Stats are sampled only while someone watches](0005-stats-on-demand.md)
