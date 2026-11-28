from datetime import UTC, datetime, timedelta

import pytest

from kiln.billing import Charge, charge, month_window, running_time

NOV = month_window("2026-11", datetime(2026, 11, 15, tzinfo=UTC))
START, END = NOV


def at(day: int, hour: int = 0, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, second, tzinfo=UTC)


def seconds(events: list[tuple[str, datetime]], until: datetime = END) -> int:
    return int(running_time(events, START, until).total_seconds())


def secs(n: float) -> timedelta:
    return timedelta(seconds=n)


class TestRunningTime:
    def test_one_run(self) -> None:
        events = [("provisioning", at(2, 9)), ("running", at(2, 9, 1)), ("stopped", at(2, 10, 31))]
        assert seconds(events) == 90 * 60

    def test_only_running_counts(self) -> None:
        events = [
            ("provisioning", at(2, 9)),
            ("running", at(2, 9, 1)),
            ("shutting_down", at(2, 10, 1)),  # leaving running ends the run
            ("stopped", at(2, 10, 2)),
            ("booting", at(2, 12)),
            ("running", at(2, 12, 1)),
            ("failed", at(2, 12, 31)),
        ]
        assert seconds(events) == 3600 + 30 * 60

    def test_a_crash_and_restart_is_two_runs_with_a_gap(self) -> None:
        events = [
            ("running", at(2, 0)),
            ("booting", at(2, 1)),  # container exited
            ("running", at(2, 1, 5)),
            ("shutting_down", at(2, 2, 5)),
        ]
        assert seconds(events) == 2 * 3600

    def test_a_run_that_is_still_going_ends_at_until(self) -> None:
        events = [("running", at(10, 12))]
        assert seconds(events, until=at(10, 15, 30)) == 3 * 3600 + 30 * 60

    def test_nothing_running_is_zero(self) -> None:
        assert seconds([]) == 0
        assert seconds([("provisioning", at(2)), ("failed", at(2, 0, 5))]) == 0

    def test_a_run_from_last_month_counts_only_from_the_first(self) -> None:
        events = [("running", datetime(2026, 10, 31, 22, tzinfo=UTC)), ("stopped", at(1, 3))]
        assert seconds(events) == 3 * 3600  # 00:00 to 03:00 on the 1st

    def test_a_run_into_next_month_counts_only_until_the_first(self) -> None:
        events = [("running", at(30, 20))]
        assert seconds(events) == 4 * 3600  # 20:00 to midnight

    def test_the_same_run_is_split_between_the_two_months(self) -> None:
        events = [("running", at(30, 20)), ("stopped", datetime(2026, 12, 1, 6, tzinfo=UTC))]
        dec = month_window("2026-12", at(1))
        assert seconds(events) == 4 * 3600
        assert running_time(events, *dec).total_seconds() == 6 * 3600

    def test_a_clock_that_stepped_back_never_gives_negative_time(self) -> None:
        events = [("running", at(2, 10)), ("stopped", at(2, 9, 59, 59))]
        assert seconds(events) == 0


class TestCharge:
    HOURLY, CAP = 7_500, 5_000_000

    def test_rounds_up_to_the_next_hour(self) -> None:
        assert charge(secs(1), self.HOURLY, self.CAP) == Charge(1, 7_500, False)
        assert charge(secs(5_400), self.HOURLY, self.CAP) == Charge(2, 15_000, False)

    def test_an_exact_hour_is_one_hour(self) -> None:
        assert charge(secs(3_600), self.HOURLY, self.CAP).billable_hours == 1
        assert charge(secs(3_601), self.HOURLY, self.CAP).billable_hours == 2

    def test_a_fraction_of_a_second_over_an_hour_is_a_second_hour(self) -> None:
        assert charge(secs(3_600.000001), self.HOURLY, self.CAP).billable_hours == 2

    def test_any_running_time_at_all_is_a_started_hour(self) -> None:
        assert charge(secs(0.2), self.HOURLY, self.CAP).billable_hours == 1

    def test_no_running_time_costs_nothing(self) -> None:
        assert charge(secs(0), self.HOURLY, self.CAP) == Charge(0, 0, False)

    def test_short_runs_are_rounded_together_not_one_by_one(self) -> None:
        events = [(s, at(2, h, m)) for h in (1, 3, 5) for s, m in (("running", 0), ("stopped", 20))]
        total = running_time(events, START, END)
        assert total == secs(3 * 20 * 60)
        assert charge(total, self.HOURLY, self.CAP).billable_hours == 1  # not three

    def test_the_monthly_cap_stops_the_bill_growing(self) -> None:
        # 720 hours at 7,500 is 5,400,000, which is over the 5,000,000 cap.
        assert charge(secs(720 * 3600), self.HOURLY, self.CAP) == Charge(720, 5_000_000, True)
        # Just under the cap is not capped.
        assert charge(secs(660 * 3600), self.HOURLY, self.CAP) == Charge(660, 4_950_000, False)

    def test_money_stays_whole_numbers(self) -> None:
        result = charge(secs(7 * 3600 + 1), 7_500, self.CAP)
        assert isinstance(result.amount_micro_usd, int)
        assert result.amount_micro_usd == 8 * 7_500


class TestMonthWindow:
    def test_a_named_month(self) -> None:
        start, end = month_window("2026-11", at(1))
        assert (start, end) == (at(1), datetime(2026, 12, 1, tzinfo=UTC))

    def test_december_ends_in_january_of_the_next_year(self) -> None:
        start, end = month_window("2026-12", at(1))
        assert end == datetime(2027, 1, 1, tzinfo=UTC)
        assert (end - start) == timedelta(days=31)

    def test_no_month_means_the_current_one(self) -> None:
        assert month_window(None, at(17, 13)) == month_window("2026-11", at(1))

    @pytest.mark.parametrize(("month", "days"), [("2026-02", 28), ("2028-02", 29), ("2026-04", 30)])
    def test_month_lengths(self, month: str, days: int) -> None:
        start, end = month_window(month, at(1))
        assert (end - start).days == days
