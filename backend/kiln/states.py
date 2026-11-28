"""The instance lifecycle.

Every status change goes through move(), so an illegal jump raises instead of quietly
corrupting a row, and every change leaves a row in instance_events.

The transitional statuses (provisioning, booting, shutting_down, deleting) are the intent: the API
sets one, and the worker makes Docker match it and then moves to the resting status.

    provisioning ──> running <──> shutting_down ──> stopped
          ^              │  │                          │
          └──────────────┘  └──> booting <─────────────┘
    any live status ──> deleting ──> deleted
    any live status ──> failed ──> deleting
"""

from sqlalchemy.ext.asyncio import AsyncSession

from kiln.models import Instance, InstanceEvent

TRANSITIONS: dict[str, frozenset[str]] = {
    "provisioning": frozenset({"running", "failed", "deleting"}),
    "booting": frozenset({"running", "failed", "deleting"}),
    # running -> booting and running -> provisioning are the worker healing a container that
    # exited or vanished behind our back. Users cannot ask for them.
    "running": frozenset({"shutting_down", "booting", "provisioning", "failed", "deleting"}),
    "shutting_down": frozenset({"stopped", "failed", "deleting"}),
    "stopped": frozenset({"booting", "failed", "deleting"}),
    "failed": frozenset({"deleting"}),
    "deleting": frozenset({"deleted", "failed"}),
    "deleted": frozenset(),
}

# What a user may ask for: the statuses it is allowed from, and the transitional status it sets.
USER_ACTIONS: dict[str, tuple[frozenset[str], str]] = {
    "start": (frozenset({"stopped"}), "booting"),
    "stop": (frozenset({"running"}), "shutting_down"),
    "delete": (frozenset(TRANSITIONS) - {"deleting", "deleted"}, "deleting"),
}


class InvalidTransition(Exception):
    pass


def move(session: AsyncSession, inst: Instance, to: str, detail: str | None = None) -> None:
    if to not in TRANSITIONS[inst.status]:
        raise InvalidTransition(f"{inst.status} -> {to} is not a legal move")
    session.add(
        InstanceEvent(instance_id=inst.id, from_status=inst.status, to_status=to, detail=detail)
    )
    inst.failure_reason = (detail or "unknown error")[:500] if to == "failed" else None
    inst.status = to


def act(session: AsyncSession, inst: Instance, action: str) -> None:
    allowed_from, target = USER_ACTIONS[action]
    if inst.status not in allowed_from:
        raise InvalidTransition(
            f"Cannot {action} an instance that is {inst.status.replace('_', ' ')}"
        )
    move(session, inst, target, f"{action} requested")
