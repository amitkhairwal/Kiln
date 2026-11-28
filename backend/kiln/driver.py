"""The only module that talks to Docker.

Containers are found by name (kiln-<instance id>), never by a stored id, so a container that
was removed and recreated is still the same instance. These calls block, so the worker runs them
in a thread.

Networking: every user gets one bridge network (kiln-u<user id>). Docker does not route between
bridge networks, which is what keeps one user's instances away from another's. Inside a user's
network an instance can be reached by its label, e.g. http://web-1:8080.
"""

from dataclasses import dataclass
from typing import Literal, Protocol

import docker
from docker.errors import APIError, DockerException, NotFound

from kiln import config

ImageName = Literal["nginx", "whoami"]


@dataclass(frozen=True)
class Image:
    ref: str
    port: int  # the TCP port the image listens on inside the container


# Users pick a name from this list. They can never pass an image reference or a command.
IMAGES: dict[ImageName, Image] = {
    "nginx": Image("nginxinc/nginx-unprivileged:1.27-alpine", 8080),
    "whoami": Image("traefik/whoami:v1.10", 80),
}

PIDS_LIMIT = 128
STOP_TIMEOUT_SECONDS = 5


class DriverError(Exception):
    pass


@dataclass(frozen=True)
class Spec:
    instance_id: int
    user_id: int
    label: str
    image: str
    cpu_millis: int
    memory_mb: int


@dataclass(frozen=True)
class Observed:
    container_id: str
    running: bool
    # The port on the host that reaches the container. Docker picks it, and picks again every
    # time the container starts, so it is read back rather than assumed.
    host_port: int | None


class Driver(Protocol):
    def inspect(self, instance_id: int) -> Observed | None: ...
    def create_and_start(self, spec: Spec) -> Observed: ...
    def start(self, instance_id: int) -> Observed: ...
    def stop(self, instance_id: int) -> None: ...
    def remove(self, instance_id: int) -> None: ...


def container_name(instance_id: int) -> str:
    return f"kiln-{instance_id}"


def network_name(user_id: int) -> str:
    return f"kiln-u{user_id}"


def _observe(container: object) -> Observed:
    attrs = container.attrs  # type: ignore[attr-defined]
    host_port = None
    for bindings in (attrs["NetworkSettings"]["Ports"] or {}).values():
        if bindings:
            host_port = int(bindings[0]["HostPort"])
            break
    return Observed(container.id, attrs["State"]["Running"], host_port)  # type: ignore[attr-defined]


class DockerDriver:
    def __init__(self) -> None:
        self.client = docker.from_env()

    def inspect(self, instance_id: int) -> Observed | None:
        try:
            return _observe(self.client.containers.get(container_name(instance_id)))
        except NotFound:
            return None
        except DockerException as e:
            raise DriverError(f"docker inspect failed: {e}") from e

    def create_and_start(self, spec: Spec) -> Observed:
        image = IMAGES[spec.image]  # type: ignore[index]
        network = network_name(spec.user_id)
        try:
            self._ensure_network(network, spec.user_id)
            container = self.client.containers.run(
                image.ref,
                name=container_name(spec.instance_id),
                detach=True,
                nano_cpus=spec.cpu_millis * 1_000_000,
                mem_limit=f"{spec.memory_mb}m",
                memswap_limit=f"{spec.memory_mb}m",  # same as mem_limit means no swap
                pids_limit=PIDS_LIMIT,
                cap_drop=["ALL"],
                security_opt=["no-new-privileges"],
                network=network,
                # The label becomes a DNS name for this container inside the user's network.
                networking_config={
                    network: self.client.api.create_endpoint_config(aliases=[spec.label])
                },
                # No host port given, so Docker picks a free one.
                ports={f"{image.port}/tcp": (config.PUBLISH_HOST, None)},
                labels={"kiln.instance": str(spec.instance_id), "kiln.user": str(spec.user_id)},
            )
            container.reload()
        except DockerException as e:
            raise DriverError(f"could not start container: {e}") from e
        return _observe(container)

    def start(self, instance_id: int) -> Observed:
        try:
            container = self.client.containers.get(container_name(instance_id))
            container.start()
            container.reload()
        except DockerException as e:
            raise DriverError(f"could not start container: {e}") from e
        return _observe(container)

    def stop(self, instance_id: int) -> None:
        try:
            container = self.client.containers.get(container_name(instance_id))
            container.stop(timeout=STOP_TIMEOUT_SECONDS)
        except DockerException as e:
            raise DriverError(f"could not stop container: {e}") from e

    def remove(self, instance_id: int) -> None:
        try:
            self.client.containers.get(container_name(instance_id)).remove(force=True)
        except NotFound:
            pass
        except DockerException as e:
            raise DriverError(f"could not remove container: {e}") from e

    def _ensure_network(self, name: str, user_id: int) -> None:
        try:
            self.client.networks.get(name)
        except NotFound:
            try:
                self.client.networks.create(
                    name, driver="bridge", labels={"kiln.user": str(user_id)}
                )
            except APIError as e:
                # Another worker created it between our check and our create. That is fine.
                if e.status_code != 409:
                    raise
