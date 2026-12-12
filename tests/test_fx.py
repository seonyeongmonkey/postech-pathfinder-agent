from datetime import date
from decimal import Decimal

from pathfinder.tools.fx import FxTable, apply_date, round_won

FRI = date(2026, 11, 20)


def test_weekend_uses_previous_friday():
    assert apply_date(date(2026, 11, 21)) == FRI  # 토
    assert apply_date(date(2026, 11, 22)) == FRI  # 일
    assert apply_date(FRI) == FRI
    assert apply_date(date(2026, 11, 23)) == date(2026, 11, 23)  # 월


def test_round_half_up_not_bankers():
    assert round_won(Decimal("2.5")) == 3      # round(2.5) == 2 (은행가)
    assert round_won(Decimal("1000.5")) == 1001
    assert round_won(Decimal("1000.49")) == 1000
    assert round_won(Decimal("-2.5")) == -3    # 환불: Excel ROUND 처럼 0에서 먼 쪽


def test_jpy_per_100_and_weekend_rate():
    fx = FxTable({("JPY", FRI): Decimal("944.76"), ("USD", FRI): Decimal("1400.5")})
    r = fx.to_krw("JPY", Decimal("10000"), date(2026, 11, 22))
    assert r.fx_date == FRI and r.unit == 100 and r.krw == 94476
    r = fx.to_krw("USD", Decimal("1"), date(2026, 11, 21))
    assert r.krw == 1401  # 1400.5 → 1401


def test_krw_and_missing_rate():
    fx = FxTable({})
    assert fx.to_krw("KRW", 15000, date(2026, 12, 25)).krw == 15000
    missing = fx.to_krw("USD", Decimal("10"), date(2026, 12, 25))
    assert missing.krw is None and missing.fx_date == date(2026, 12, 25)
