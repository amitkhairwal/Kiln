"""What an instance costs, worked out from its event history.

Nothing is counted while the instance runs. The bill is derived afterwards from instance_events,
which is append-only, so it cannot drift from what happened and a missed job cannot lose usage.

The rules:
- Only time spent `running` is billed. Provisioning, booting, stopped and failed are free.
- A month's running time for one instance is rounded up to whole hours, once. Rounding each run
  separately would charge ten hours for ten short restarts.
- The result is capped at the plan's monthly cap.
- Months are calendar months in UTC. A run that crosses midnight on the 1st is split between them.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

HOUR = timedelta(hours=1)


@dataclass(frozen=True)
class Charge:
    billable_hours: int
    amount_micro_usd: int
    capped: bool


def month_window(month: str | None, now: datetime) -> tuple[datetime, datetime]:
    """The [start, end) of a month given as 'YYYY-MM', or of the current month if None."""
    if month is None:
        year, number = now.year, now.month
    else:
        year, number = int(month[:4]), int(month[5:7])
    start = datetime(year, number, 1, tzinfo=UTC)
    end = datetime(year + number // 12, number % 12 + 1, 1, tzinfo=UTC)
    return start, end


def _overlap(a: datetime, b: datetime, start: datetime, end: datetime) -> timedelta:
    return max(timedelta(0), min(b, end) - max(a, start))


def running_time(
    events: Iterable[tuple[str, datetime]], start: datetime, until: datetime
) -> timedelta:
    """Time spent running inside [start, until).

    `events` are (status entered, when), oldest first. A run starts at an event that enters
    running and ends at the next event, whatever it is. A run with no later event is still going
    and ends at `until`.
    """
    total = timedelta(0)
    since: datetime | None = None
    for status, at in events:
        if since is not None:
            total += _overlap(since, at, start, until)
            since = None
        if status == "running":
            since = at
    if since is not None:
        total += _overlap(since, until, start, until)
    return total


def charge(running: timedelta, hourly_micro_usd: int, monthly_cap_micro_usd: int) -> Charge:
    # Ceiling division on exact timedeltas: any time at all is a started hour, and an exact hour
    # is one hour. No floats, so no fraction of a second can tip it either way.
    hours = -(-running // HOUR)
    gross = hours * hourly_micro_usd
    return Charge(hours, min(gross, monthly_cap_micro_usd), gross > monthly_cap_micro_usd)
