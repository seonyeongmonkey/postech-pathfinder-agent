"""lec04_02 도구 패턴(결정적 계산 도구): 숙박 인정 박수와 비례 금액 (PF-R3).

인정 박수 = max(0, min(체크아웃, 종료일+1) − max(체크인, 시작일−1))
비례 금액 = 숙박비 × 인정 박수 / 총 박수 (원 단위 사사오입)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from pathfinder.domain.rules import Rules, load_rules
from pathfinder.tools.fx import round_won


@dataclass(frozen=True)
class LodgingNights:
    total: int
    ok: int
    ok_from: date   # 인정 체크인 하한
    ok_to: date     # 인정 체크아웃 상한

    @property
    def excess(self) -> bool:
        return self.ok < self.total


def lodging_window(event_start: date, event_end: date, rules: Rules | None = None) -> tuple[date, date]:
    rules = rules or load_rules()
    lo = event_start - timedelta(days=rules.nights_before)
    hi = event_end + timedelta(days=1 + rules.nights_after)
    return lo, hi


def lodging_nights(
    check_in: date, check_out: date, event_start: date, event_end: date, rules: Rules | None = None
) -> LodgingNights:
    lo, hi = lodging_window(event_start, event_end, rules)
    total = (check_out - check_in).days
    ok = max(0, (min(check_out, hi) - max(check_in, lo)).days)
    return LodgingNights(total=total, ok=ok, ok_from=lo, ok_to=hi)


def prorate(krw: int, nights_ok: int, nights_total: int) -> int:
    """숙박비 × 인정 박수 / 총 박수, 원 단위 사사오입."""
    if nights_total <= 0:
        return krw
    return round_won(Decimal(krw) * nights_ok / nights_total)
