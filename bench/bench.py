"""Measures a running kiln stack: provisioning time, recovery from a killed container, and whether
the quota and idempotency checks hold up under parallel requests.

Needs only Python 3 and the docker CLI. Start the stack with the rate limit raised, because this
polls much faster than a person would:

    USER_RATE_BURST=100000 USER_RATE_PER_SECOND=100000 docker compose up --build -d
    python bench/bench.py

It makes its own user and removes the instances it creates.
"""

import argparse
import json
import math
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor

POLL = 0.1
PASSWORD = "correct horse battery"


def lower(headers) -> dict[str, str]:
    return {name.lower(): value for name, value in headers.items()}


class Api:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.token = ""

    def call(self, method: str, path: str, body: object = None, headers: dict | None = None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                raw = res.read()
                return res.status, lower(res.headers), (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            raw = e.read()
            return e.code, lower(e.headers), (json.loads(raw) if raw else None)

    def create(self, label: str, headers: dict | None = None):
        body = {"label": label, "plan_id": "kiln-nano", "image": "whoami"}
        return self.call("POST", "/instances", body, headers)

    def instances(self) -> list[dict]:
        status, _, body = self.call("GET", "/instances?page_size=100")
        if status == 429:
            sys.exit("Rate limited. Start the stack with USER_RATE_BURST and USER_RATE_PER_SECOND raised.")
        assert status == 200, (status, body)
        return body["data"]

    def status_of(self, instance_id: int) -> str:
        status, _, body = self.call("GET", f"/instances/{instance_id}")
        if status == 429:
            sys.exit("Rate limited. Start the stack with USER_RATE_BURST and USER_RATE_PER_SECOND raised.")
        return "gone" if status == 404 else body["status"]


def wait_for(api: Api, instance_id: int, want: str, seconds: float = 120) -> float:
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        current = api.status_of(instance_id)
        if current == want:
            return time.monotonic() - start
        if current == "failed":
            sys.exit(f"instance {instance_id} failed while waiting for {want}")
        time.sleep(POLL)
    sys.exit(f"instance {instance_id} never became {want}")


def clear(api: Api) -> None:
    """Delete every instance and wait until they are gone.

    A delete answers 409 while the worker holds that instance, so it is repeated until it is taken.
    """
    deadline = time.monotonic() + 120
    while True:
        left = api.instances()
        if not left:
            return
        if time.monotonic() > deadline:
            sys.exit("instances were not removed: " + ", ".join(f"{i['id']}={i['status']}" for i in left))
        for i in left:
            if i["status"] != "deleting":
                api.call("DELETE", f"/instances/{i['id']}")
        time.sleep(0.5)


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def summary(values: list[float]) -> str:
    return (
        f"n={len(values)}  min {min(values):.2f}s  p50 {statistics.median(values):.2f}s  "
        f"p95 {percentile(values, 95):.2f}s  max {max(values):.2f}s"
    )


def docker(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True)


def provisioning(api: Api, count: int) -> None:
    print(f"\n== Provisioning: create to running, one at a time ({count} runs)")
    times: list[float] = []
    for n in range(count):
        started = time.monotonic()
        status, _, body = api.create(f"bench-{n}-{uuid.uuid4().hex[:6]}")
        assert status == 202, (status, body)
        wait_for(api, body["id"], "running")
        times.append(time.monotonic() - started)
        if (n + 1) % 5 == 0:
            clear(api)  # the quota is 5, so start over
    clear(api)
    print(summary(times))

    print("\n== Provisioning: five created at once")
    started = time.monotonic()
    ids = [api.create(f"burst-{n}-{uuid.uuid4().hex[:6]}")[2]["id"] for n in range(5)]
    finish: dict[int, float] = {}
    while len(finish) < len(ids):
        for i in ids:
            if i not in finish and api.status_of(i) == "running":
                finish[i] = time.monotonic() - started
        if time.monotonic() - started > 120:
            sys.exit("the burst did not finish within 120s")
        time.sleep(POLL)
    print(f"first running after {min(finish.values()):.2f}s, last after {max(finish.values()):.2f}s")
    print("(one worker handles one instance at a time, so these queue)")
    clear(api)


def recovery(api: Api, count: int) -> None:
    print(f"\n== Recovery: docker kill on a running instance ({count} kills)")
    status, _, body = api.create(f"recover-{uuid.uuid4().hex[:6]}")
    assert status == 202, (status, body)
    iid = body["id"]
    wait_for(api, iid, "running")
    name = f"kiln-{iid}"
    container_up: list[float] = []
    api_running: list[float] = []
    for _ in range(count):
        time.sleep(1)  # let the worker finish its check after the last recovery
        killed = docker("kill", name)
        if killed.returncode != 0:
            sys.exit(f"docker kill failed: {killed.stderr.strip()}")
        t0 = time.monotonic()
        while docker("inspect", "-f", "{{.State.Running}}", name).stdout.strip() != "true":
            if time.monotonic() - t0 > 60:
                sys.exit("container was not restarted within 60s")
        container_up.append(time.monotonic() - t0)
        while api.status_of(iid) != "running":
            if time.monotonic() - t0 > 60:
                sys.exit("instance did not return to running within 60s")
            time.sleep(POLL)
        api_running.append(time.monotonic() - t0)
    clear(api)
    print("container running again: " + summary(container_up))
    print("API reports running:      " + summary(api_running))
    print("(bounded by the worker's 5s drift check plus its 1s poll)")


def quota_race(api: Api, parallel: int) -> None:
    print(f"\n== Quota: {parallel} creates at the same moment, limit is 5")
    clear(api)
    gate = threading.Barrier(parallel)

    def one(n: int) -> int:
        gate.wait()
        return api.create(f"race-{n}-{uuid.uuid4().hex[:6]}")[0]

    with ThreadPoolExecutor(parallel) as pool:
        codes = list(pool.map(one, range(parallel)))
    counts = {c: codes.count(c) for c in sorted(set(codes))}
    held = len(api.instances())
    print(f"responses: {counts}")
    print(f"instances that exist: {held}")
    ok = counts.get(202, 0) == 5 and held == 5
    print("PASS: exactly 5 were created" if ok else "FAIL: the quota was not held")
    clear(api)
    if not ok:
        sys.exit(1)


def idempotency_race(api: Api, parallel: int) -> None:
    print(f"\n== Idempotency: {parallel} identical requests with one key")
    clear(api)
    key = {"Idempotency-Key": uuid.uuid4().hex}
    gate = threading.Barrier(parallel)

    def one(_: int):
        gate.wait()
        status, headers, body = api.create("same-request", key)
        return status, headers.get("idempotent-replayed") == "true", body and body.get("id")

    with ThreadPoolExecutor(parallel) as pool:
        results = list(pool.map(one, range(parallel)))
    ids = {r[2] for r in results}
    replays = sum(1 for r in results if r[1])
    held = len(api.instances())
    print(f"statuses: {sorted({r[0] for r in results})}, replays: {replays}, distinct ids: {len(ids)}, exist: {held}")
    ok = held == 1 and len(ids) == 1 and replays == parallel - 1  # all but the first are replays
    print("PASS: one instance, every caller got its answer" if ok else "FAIL: duplicates were created")
    clear(api)
    if not ok:
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:8080/api")
    parser.add_argument("--runs", type=int, default=15, help="sequential provisioning samples")
    parser.add_argument("--kills", type=int, default=10)
    parser.add_argument("--parallel", type=int, default=50)
    parser.add_argument("--cleanup", metavar="EMAIL", help="delete what an earlier, interrupted run left behind")
    parser.add_argument("--skip", nargs="*", default=[], choices=["provisioning", "recovery", "quota", "idempotency"])
    args = parser.parse_args()

    api = Api(args.url)
    if args.cleanup:
        api.token = api.call("POST", "/auth/login", {"email": args.cleanup, "password": PASSWORD})[2]["access_token"]
        clear(api)
        print("cleared")
        return
    if "recovery" not in args.skip and docker("version", "--format", "{{.Server.Version}}").returncode != 0:
        sys.exit("docker is not reachable from here (needed to kill a container)")
    creds = {"email": f"bench-{uuid.uuid4().hex[:8]}@example.com", "password": PASSWORD}
    assert api.call("POST", "/auth/signup", creds)[0] == 201, "signup failed (rate limited? wait a minute)"
    print(f"user {creds['email']}  (python bench/bench.py --cleanup <email> removes its instances)")
    api.token = api.call("POST", "/auth/login", creds)[2]["access_token"]

    steps = {
        "provisioning": lambda: provisioning(api, args.runs),
        "recovery": lambda: recovery(api, args.kills),
        "quota": lambda: quota_race(api, args.parallel),
        "idempotency": lambda: idempotency_race(api, 20),
    }
    print(f"kiln at {args.url}")
    for name, step in steps.items():
        if name not in args.skip:
            step()


if __name__ == "__main__":
    main()
