# 1. Instance state lives in one status column

## Decision

An instance has a single `status`. Steady states are `running`, `stopped` and `failed`. Moving
between them goes through transitional states: `provisioning`, `booting`, `stopping`, `deleting`.
Every change goes through `states.move()`, which checks the move against a transitions table and
appends a row to `instance_events`.

## Considered

A `desired_state` column next to `actual_state`, the way Kubernetes does it. It is more general, but
here the only intents are start, stop and delete, and a transitional status already says which one
is in progress (`stopping` means stop was asked for). Two columns also allow combinations that mean
nothing and need rules to reject.

## Costs

The reconciler has to infer intent from the status. That is fine for three intents. If kiln gains
resize or migrate, a second column will be worth adding.

## Why it matters later

The event log is append-only and written in the same transaction as the status change, so it can
never disagree with the status. Billing ([4](0004-billing-from-events.md)) relies on this.
