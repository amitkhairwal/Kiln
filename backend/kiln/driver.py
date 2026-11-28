"""The only module that talks to Docker.

Containers are found by name (kiln-<instance id>), never by a stored id, so a container that
was removed and recreated is still the same instance. These calls block, so the worker runs them
in a thread.
"""

from dataclasses import dataclass
from typing import Literal, Protocol

import docker
from docker.errors import DockerException, NotFound

ImageName = Literal["nginx", "whoami"]

# Users pick a name from this list. They can never pass an image reference or a command.
IMAGES: dict[ImageName, str] = {
    "nginx": "nginxinc/nginx-unprivileged:1.27-alpine",
    "whoami": "traefik/whoami:v1.10",
}

PIDS_LIMIT = 128
STOP_TIMEOUT_SECONDS = 5


class DriverError(Exception):
    pass


@dataclass(frozen=True)
class Spec:
    instance_id: int
    user_id: int
    image: str
    cpu_millis: int
    memory_mb: int


@dataclass(frozen=True)
class Observed:
    container_id: str
    running: bool


class Driver(Protocol):
    def inspect(self, instance_id: int) -> Observed | None: ...
    def create_and_start(self, spec: Spec) -> str: ...
    def start(self, instance_id: int) -> None: ...
    def stop(self, instance_id: int) -> None: ...
    def remove(self, instance_id: int) -> None: ...


def container_name(instance_id: int) -> str:
    return f"kiln-{instance_id}"


class DockerDriver:
    def __init__(self) -> None:
        self.client = docker.from_env()

    def inspect(self, instance_id: int) -> Observed | None:
        try:
            c = self.client.containers.get(container_name(instance_id))
        except NotFound:
            return None
        except DockerException as e:
            raise DriverError(f"docker inspect failed: {e}") from e
        return Observed(c.id, c.attrs["State"]["Running"])

    def create_and_start(self, spec: Spec) -> str:
        try:
            c = self.client.containers.run(
                IMAGES[spec.image],  # type: ignore[index]
                name=container_name(spec.instance_id),
                detach=True,
                nano_cpus=spec.cpu_millis * 1_000_000,
                mem_limit=f"{spec.memory_mb}m",
                memswap_limit=f"{spec.memory_mb}m",  # same as mem_limit means no swap
                pids_limit=PIDS_LIMIT,
                cap_drop=["ALL"],
                security_opt=["no-new-privileges"],
                labels={"kiln.instance": str(spec.instance_id), "kiln.user": str(spec.user_id)},
            )
        except DockerException as e:
            raise DriverError(f"could not start container: {e}") from e
        return str(c.id)

    def start(self, instance_id: int) -> None:
        self._do(instance_id, lambda c: c.start())

    def stop(self, instance_id: int) -> None:
        self._do(instance_id, lambda c: c.stop(timeout=STOP_TIMEOUT_SECONDS))

    def remove(self, instance_id: int) -> None:
        try:
            self.client.containers.get(container_name(instance_id)).remove(force=True)
        except NotFound:
            pass
        except DockerException as e:
            raise DriverError(f"could not remove container: {e}") from e

    def _do(self, instance_id: int, action) -> None:  # type: ignore[no-untyped-def]
        try:
            action(self.client.containers.get(container_name(instance_id)))
        except DockerException as e:
            raise DriverError(str(e)) from e
