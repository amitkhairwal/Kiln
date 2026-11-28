# 5. Stats are sampled only while someone watches

## Decision

A browser holding a stats socket keeps a Redis key alive (`stats:watch:<id>`, 15 s expiry, renewed
every 5 s). The worker samples only instances with such a key and publishes on `stats:<id>`. The
API forwards the channel to the browser.

## Why

Docker takes about a second to return one stats sample for a container. Sampling every running
instance on a timer would spend that on screens nobody has open and grow with the number of
instances rather than the number of viewers.

## Considered

- The browser polling a REST endpoint. Each request would block on Docker for a second, and two
  viewers of one instance would each pay for it. Pub/sub gives viewers one sample between them.
- The API calling Docker itself. The API has no Docker access by design.

## Costs

A watched instance has up to a two second delay before its first sample, and a worker that is down
means a silent panel. The page shows "reconnecting" if nothing arrives, and the client retries with
backoff, but not on the server's own refusals (bad token, not found, rate limited).

## Authentication

The token is sent as the first message, not in the URL. Browsers cannot set headers on a WebSocket,
and a URL is written to access logs.
