"""Time per item, breaks included (DESIGN.md §9.4, §9.7)."""

from datetime import datetime, timedelta

from tieout.reports.times import LABEL, ItemTime, middle, report


def at(minute: int, hour: int = 10) -> datetime:
    return datetime(2027, 1, 2, hour, minute)


def test_a_break_counts() -> None:
    t3 = ItemTime(1, at(0), at(23), at(23))
    assert t3.to_first == t3.to_last == timedelta(minutes=23)


def test_a_corrected_item_has_two_times() -> None:
    t5 = ItemTime(1, at(0), at(5), at(12))
    assert (t5.to_first, t5.to_last) == (timedelta(minutes=5), timedelta(minutes=12))


def test_an_item_still_waiting_has_no_last_time() -> None:
    sent_back = ItemTime(1, at(0), at(5), at(6), unsettled=True)
    assert (sent_back.to_first, sent_back.to_last) == (timedelta(minutes=5), None)


def test_an_item_decided_before_it_was_opened_is_listed_but_not_timed() -> None:
    late, never = ItemTime(1, at(9), at(5), at(5)), ItemTime(2, None, at(5), at(5))
    assert late.to_first is late.to_last is never.to_first is never.to_last is None
    assert "2 decided without being opened first" in report("x", [late, never])


def test_one_long_break_barely_moves_the_median() -> None:
    times = [timedelta(seconds=n) for n in (10, 11, 12)] + [timedelta(minutes=20)]
    assert middle(times) == timedelta(seconds=11.5)
    assert middle([]) is None


def test_the_report_says_simulated_testers() -> None:
    text = report("copy", [ItemTime(7, at(0), at(5), at(12))])
    assert LABEL in text
    assert "0:05:00" in text
    assert "0:12:00" in text
