"""lec04_02 도구 패턴: 신청건의 항목별 도구 계산 결과(LineCalc)를 한 번에 만든다.

M2에서 BaseTool 래퍼(inspect_lines)가 이 함수를 불러 LLM에 요약을 주고 artifact 로 LineCalc 를 넘긴다.
"""

from __future__ import annotations

from pathfinder.domain.models import Claim, LineCalc
from pathfinder.domain.rules import Rules, load_rules
from pathfinder.tools import checks
from pathfinder.tools.fx import FxTable
from pathfinder.tools.schedule import lodging_nights, prorate


def compute_line_calcs(claim: Claim, fx: FxTable, rules: Rules | None = None) -> dict[int, LineCalc]:
    rules = rules or load_rules()
    dups = checks.duplicate_receipts(claim.lines)
    out: dict[int, LineCalc] = {}
    for line in claim.lines:
        f = fx.to_krw(line.currency, line.amount_foreign, line.pay_date)
        category, basis = checks.classify_item(line.item, line.detail, rules)
        calc = LineCalc(
            line_no=line.line_no,
            fx_date=f.fx_date,
            fx_rate=f.rate,
            fx_unit=f.unit,
            correct_krw=f.krw,
            duplicate=line.line_no in dups,
            holiday=checks.is_holiday(f.fx_date, rules),
            undecided_note=checks.undecided_note(line.note, rules),
            category_hint=category,
            category_basis=basis,
        )
        if rules.item_aliases.get(line.item, line.item) in rules.transport_columns or category in (
            "국내교통비", "현지교통비"
        ):
            cat, kw = checks.classify_transport(line.detail, rules)
            calc.transport_hint = f"{cat}(키워드: {kw})" if kw else None
        if line.check_in and line.check_out:
            n = lodging_nights(line.check_in, line.check_out, claim.event_start, claim.event_end, rules)
            calc.nights_total, calc.nights_ok = n.total, n.ok
            calc.lodging_ok_from, calc.lodging_ok_to = n.ok_from, n.ok_to
            if n.excess and f.krw is not None:
                calc.prorated_krw = prorate(f.krw, n.ok, n.total)
        out[line.line_no] = calc
    return out
