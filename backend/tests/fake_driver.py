"""A Driver that keeps containers in a dict, so the worker can be tested without Docker."""

import time
from dataclasses import replace

from kiln.driver import DriverError, Observed, Spec


class FakeDriver:
    def __init__(self) -> None:
        self.containers: dict[int, Observed] = {}
        self.specs: dict[int, Spec] = {}
        self.creates = 0
        self.create_delay = 0.0
        self.fail_create: str | None = None
        self.down = False

    # Driver interface

    def inspect(self, instance_id: int) -> Observed | None:
        if self.down:
            raise DriverError("cannot connect to the docker daemon")
        return self.containers.get(instance_id)

    def create_and_start(self, spec: Spec) -> str:
        time.sleep(self.create_delay)
        if self.fail_create:
            raise DriverError(self.fail_create)
        self.creates += 1
        container_id = f"fake-{spec.instance_id}-{self.creates}"
        self.containers[spec.instance_id] = Observed(container_id, running=True)
        self.specs[spec.instance_id] = spec
        return container_id

    def start(self, instance_id: int) -> None:
        self.containers[instance_id] = replace(self.containers[instance_id], running=True)

    def stop(self, instance_id: int) -> None:
        self.containers[instance_id] = replace(self.containers[instance_id], running=False)

    def remove(self, instance_id: int) -> None:
        self.containers.pop(instance_id, None)

    # Things that happen to a container behind kiln's back

    def kill(self, instance_id: int) -> None:
        self.stop(instance_id)

    def vanish(self, instance_id: int) -> None:
        self.containers.pop(instance_id, None)
