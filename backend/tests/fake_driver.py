"""A Driver that keeps containers in a dict, so the worker can be tested without Docker."""

import time
from dataclasses import replace

from kiln.driver import DriverError, Observed, Spec, Stats, network_name


class FakeDriver:
    def __init__(self) -> None:
        self.containers: dict[int, Observed] = {}
        self.specs: dict[int, Spec] = {}
        self.networks: set[str] = set()
        self.creates = 0
        self.create_delay = 0.0
        self.fail_create: str | None = None
        self.down = False
        self._next_port = 40_000
        self.stats_calls: list[int] = []
        self.cpu_percent = 12.5
        self.stats_fail: set[int] = set()

    def _new_port(self) -> int:
        # Like Docker, hand out a different host port every time a container starts.
        self._next_port += 1
        return self._next_port

    # Driver interface

    def inspect(self, instance_id: int) -> Observed | None:
        if self.down:
            raise DriverError("cannot connect to the docker daemon")
        return self.containers.get(instance_id)

    def stats(self, instance_id: int) -> Stats | None:
        self.stats_calls.append(instance_id)
        if instance_id in self.stats_fail:
            raise DriverError("docker stats failed")
        seen = self.containers.get(instance_id)
        if seen is None or not seen.running:
            return None
        return Stats(self.cpu_percent, 64 * 1024 * 1024, 256 * 1024 * 1024)

    def create_and_start(self, spec: Spec) -> Observed:
        time.sleep(self.create_delay)
        if self.fail_create:
            raise DriverError(self.fail_create)
        self.creates += 1
        self.networks.add(network_name(spec.user_id))
        self.specs[spec.instance_id] = spec
        seen = Observed(f"fake-{spec.instance_id}-{self.creates}", True, self._new_port())
        self.containers[spec.instance_id] = seen
        return seen

    def start(self, instance_id: int) -> Observed:
        seen = replace(self.containers[instance_id], running=True, host_port=self._new_port())
        self.containers[instance_id] = seen
        return seen

    def stop(self, instance_id: int) -> None:
        self.containers[instance_id] = replace(
            self.containers[instance_id], running=False, host_port=None
        )

    def remove(self, instance_id: int) -> None:
        self.containers.pop(instance_id, None)

    # Things that happen to a container behind kiln's back

    def kill(self, instance_id: int) -> None:
        self.stop(instance_id)

    def vanish(self, instance_id: int) -> None:
        self.containers.pop(instance_id, None)

    def restart(self, instance_id: int) -> None:
        self.start(instance_id)
