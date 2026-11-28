# 4. Billing is computed from events, not counted

## Decision

`GET /usage` works out each month from `instance_events` when asked. Only time in `running` is
billed. An instance's running time for the month is rounded up to whole hours once, then limited to
the plan's monthly cap. Months are UTC calendar months and a run across the boundary is split.
Money is integer micro-dollars.

## Considered

A job that adds an hour to a counter while an instance runs. It is simple to read, but a missed
tick, a restart of the job, or a crash loses time with nothing to show for it, and a bug cannot be
fixed after the fact. Recomputing from events can be corrected by fixing the code.

## Costs

The query reads every event of a user's instances for the month. That is fine at this scale. Past
it, the answer for a closed month can be stored, since a past month never changes.

Events are stamped when the database saves them. A worker that was down while a container kept
running still bills that time as running. The reconciler's drift check narrows this but cannot
remove it.

## Smaller choices

- Rounding once per instance per month, not per run. Ten short restarts are one hour, not ten.
- Exact `timedelta` arithmetic, not floats. A first version floored to whole seconds and silently
  dropped a run shorter than one second. A test with real worker events found it.
