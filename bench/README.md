# Benchmarks

`bench.py` measures a running stack from the outside, through the same API a user would call. It
needs Python 3 and the docker CLI, nothing else.

```bash
USER_RATE_BURST=100000 USER_RATE_PER_SECOND=100000 docker compose up --build -d
python bench/bench.py
```

The rate limit is raised only because the script polls every 100 ms, far faster than a person.
Everything else runs with the defaults.

| Step | What it measures |
|------|------------------|
| provisioning | Time from `POST /instances` until the API reports `running`, one instance at a time, then five at once |
| recovery | `docker kill` on a running instance, then time until the container is back and the API says `running` |
| quota | 50 creates released at the same moment against a limit of 5. Passes only if exactly 5 exist afterwards |
| idempotency | 20 identical requests with one `Idempotency-Key`. Passes only if one instance exists and the other 19 are replays |

`--skip recovery quota` leaves steps out, and `--runs`, `--kills` and `--parallel` change the sample
sizes. The script creates its own user and deletes what it creates.

## Reading the results

Provisioning times include the image already being on the machine. Pull `traefik/whoami:v1.10`
first, or the first run will measure the download.

Recovery is bounded by the worker's design, not by Docker: a running instance is compared with its
container at most every 5 seconds, and the worker polls every second.

Numbers depend on the machine. Record them with the hardware and Docker version they came from.
