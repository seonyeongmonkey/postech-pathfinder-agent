from datetime import date

from pathfinder.tools.schedule import lodging_nights, lodging_window, prorate

START, END = date(2026, 11, 22), date(2026, 11, 25)


def test_window_is_day_before_start_to_day_after_end():
    assert lodging_window(START, END) == (date(2026, 11, 21), date(2026, 11, 26))


def test_nights_inside_window():
    n = lodging_nights(date(2026, 11, 21), date(2026, 11, 26), START, END)
    assert (n.total, n.ok, n.excess) == (5, 5, False)


def test_personal_nights_before_and_after():
    n = lodging_nights(date(2026, 11, 19), date(2026, 11, 28), START, END)
    assert (n.total, n.ok, n.excess) == (9, 5, True)


def test_stay_entirely_outside_window():
    n = lodging_nights(date(2026, 11, 27), date(2026, 11, 29), START, END)
    assert (n.total, n.ok) == (2, 0)


def test_prorate_half_up():
    assert prorate(900000, 5, 9) == 500000
    assert prorate(100001, 1, 2) == 50001   # 50000.5 → 50001
    assert prorate(120000, 0, 2) == 0
