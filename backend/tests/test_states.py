import itertools

import pytest

from kiln.models import STATUSES, Instance
from kiln.states import TRANSITIONS, USER_ACTIONS, InvalidTransition, move


class FakeSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        self.added.append(obj)


def instance(status: str) -> Instance:
    return Instance(id=1, user_id=1, label="web", plan_id="kiln-nano", image="nginx", status=status)


def test_every_status_is_covered_by_the_table() -> None:
    assert set(TRANSITIONS) == set(STATUSES)
    for targets in TRANSITIONS.values():
        assert targets <= set(STATUSES)


@pytest.mark.parametrize(
    ("src", "dst"),
    [(a, b) for a, b in itertools.product(STATUSES, STATUSES) if b not in TRANSITIONS[a]],
)
def test_illegal_moves_are_rejected_and_leave_no_trace(src: str, dst: str) -> None:
    inst, session = instance(src), FakeSession()
    with pytest.raises(InvalidTransition):
        move(session, inst, dst)  # type: ignore[arg-type]
    assert inst.status == src
    assert session.added == []


def test_a_legal_move_writes_one_event_and_sets_the_reason() -> None:
    inst, session = instance("running"), FakeSession()
    move(session, inst, "failed", "out of memory")  # type: ignore[arg-type]
    assert inst.status == "failed"
    assert inst.failure_reason == "out of memory"
    assert len(session.added) == 1

    move(session, inst, "deleting")  # type: ignore[arg-type]
    assert inst.failure_reason is None


def test_deleted_is_final() -> None:
    assert TRANSITIONS["deleted"] == frozenset()


def test_user_actions_only_use_moves_the_table_allows() -> None:
    for sources, target in USER_ACTIONS.values():
        for src in sources:
            assert target in TRANSITIONS[src]
