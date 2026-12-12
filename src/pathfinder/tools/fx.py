"""lec04_02 도구 패턴(결정적 계산 도구): 환율 적용일과 원화 환산 (PF-R4).

- 토·일 결제는 직전 금요일 환율
- JPY 는 100엔 단위 고시 → 금액 × 환율 / 100
- 원 단위 사사오입: Decimal + ROUND_HALF_UP (파이썬 round() 는 은행가 반올림이라 쓰지 않는다)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

DEFAULT_UNITS = {"JPY": 100}


def round_won(x: Decimal | int | float | str) -> int:
    """원 단위 사사오입. 음수(환불)는 Excel ROUND 처럼 0에서 먼 쪽으로."""
    return int(Decimal(str(x)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def apply_date(pay_date: date) -> date:
    """환율 적용일: 토(5)·일(6)은 직전 금요일, 평일은 그날."""
    return pay_date - timedelta(days=max(0, pay_date.weekday() - 4))


@dataclass(frozen=True)
class FxResult:
    fx_date: date | None      # KRW 는 None
    rate: Decimal | None      # KRW 는 1, 고시 없음은 None
    unit: int
    krw: int | None           # 고시 환율이 없으면 None


class FxTable:
    """rates[(통화, 고시일)] = 매매기준율. 테스트셋은 가상 환율, 운영 시 ECOS 고시값으로 교체."""

    def __init__(self, rates: dict[tuple[str, date], Decimal], units: dict[str, int] | None = None):
        self.rates = rates
        self.units = {**DEFAULT_UNITS, **(units or {})}

    def unit(self, currency: str) -> int:
        return self.units.get(currency, 1)

    def rate(self, currency: str, fx_date: date) -> Decimal | None:
        return self.rates.get((currency, fx_date))

    def to_krw(self, currency: str, amount: Decimal | int | float, pay_date: date) -> FxResult:
        if currency == "KRW":
            return FxResult(None, Decimal(1), 1, round_won(amount))
        d = apply_date(pay_date)
        r = self.rate(currency, d)
        u = self.unit(currency)
        if r is None:
            return FxResult(d, None, u, None)
        return FxResult(d, r, u, round_won(Decimal(str(amount)) * r / u))
