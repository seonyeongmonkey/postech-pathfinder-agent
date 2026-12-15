"""lec04_02 도구 패턴: 신청건의 항목별 도구 계산 결과(LineCalc)를 한 번에 만든다.

- compute_line_calcs: 결정적 계산 (rules 모드, 검증자도 직접 부른다)
- InspectLinesTool: 판정 에이전트용. 계산 결과를 LLM이 읽기 좋은 표로 주고, artifact 로 LineCalc 를 넘긴다.
  LLM에는 칸 이름과 내역, 교통 키워드 분류만 주고 최종 항목 분류(category_hint)는 주지 않는다.
  분류는 LLM이 내역을 읽고 정한다.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pathfinder.core.tool import BaseTool, ToolResult
from pathfinder.domain.models import Claim, LineCalc
from pathfinder.domain.rules import Rules, load_rules
from pathfinder.tools import checks
from pathfinder.tools.fx import FxTable
from pathfinder.tools.schedule import lodging_nights, prorate
from pathfinder.tools.schemas import INSPECT_LINES_PARAMS

if TYPE_CHECKING:
    from pathfinder.agents.judge.state import JudgeState

WEEKDAYS = "월화수목금토일"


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


def _d(d) -> str:
    return f"{d.isoformat()}({WEEKDAYS[d.weekday()]})" if d else "-"


def render_claim(claim: Claim, calcs: dict[int, LineCalc]) -> str:
    """LLM이 읽을 신청건 요약. 모든 숫자는 도구가 계산한 값이다."""
    reason = {True: "Y", False: "N", None: "-"}[claim.reason_doc]
    out = [
        f"신청 {claim.claim_id} | {'국내' if claim.domestic else '해외'} ({claim.country} {claim.city}) | "
        f"활동 유형 {claim.activity_type or '-'}",
        f"학회 {_d(claim.event_start)} ~ {_d(claim.event_end)} | 출발 {_d(claim.depart)} 복귀 {_d(claim.return_)} | "
        f"일정 변경 {'Y' if claim.schedule_changed else 'N'}, 사유서 첨부 {reason}",
        "",
    ]
    by_receipt: dict[str, list[int]] = {}
    for line in claim.lines:
        by_receipt.setdefault(line.receipt_no, []).append(line.line_no)
    for line in claim.lines:
        c = calcs[line.line_no]
        out.append(
            f"#{line.line_no} [칸: {line.item}] {line.detail} | 영수증 {line.receipt_no} | "
            f"결제 {_d(line.pay_date)} {line.currency} {line.amount_foreign:,} | 신청 {line.claimed_krw:,}원 | "
            f"증빙 {'Y' if line.has_evidence else 'N ← 증빙 없음(D3 확인)'}"
        )
        if line.currency == "KRW":
            fx = f"원화 결제 → 계산 {c.correct_krw:,}원"
        elif c.correct_krw is None:
            fx = f"환율 적용일 {_d(c.fx_date)} 고시 환율 없음"
        else:
            unit = f"/{c.fx_unit}" if c.fx_unit != 1 else ""
            fx = f"환율 적용일 {_d(c.fx_date)} 매매기준율 {c.fx_rate}{unit} → 계산 {c.correct_krw:,}원"
        if c.prorated_krw is not None:
            # 숙박 초과 박이 있으면 비교 대상은 비례 금액이다. 전체 금액과의 비교는 보여 주지 않는다.
            match = "숙박 초과 박이 있어 신청 금액은 아래 비례 금액과 비교"
        elif c.correct_krw is None:
            match = "-"
        else:
            match = "신청 금액과 " + ("일치" if c.correct_krw == line.claimed_krw else "불일치")
        same = by_receipt[line.receipt_no]
        if len(same) == 1:
            dup = "중복 영수증 N"
        elif c.duplicate:
            dup = f"중복 영수증 Y (같은 영수증이 #{same[0]}에 먼저 있음, 이 항목이 중복)"
        else:
            others = ", ".join(f"#{n}" for n in same if n != line.line_no)
            dup = f"중복 영수증 N (같은 영수증이 {others}에도 있으나 이 항목이 첫 청구라 정상)"
        out.append(f"   {fx} ({match}) | {dup} | 환율 적용일 공휴일 {'Y' if c.holiday else 'N'}")
        if c.nights_total is not None:
            pr = ""
            if c.prorated_krw is not None:
                same = "일치" if c.prorated_krw == line.claimed_krw else "불일치"
                pr = f", 비례 금액 {c.prorated_krw:,}원 (신청 금액과 {same})"
            out.append(
                f"   숙박 {_d(line.check_in)} ~ {_d(line.check_out)}: 총 {c.nights_total}박, 인정 {c.nights_ok}박 "
                f"(인정 범위 체크인 {c.lodging_ok_from} ~ 체크아웃 {c.lodging_ok_to}){pr}"
            )
        if line.note:
            flag = " ← 규칙 미정 키워드" if c.undecided_note else ""
            out.append(f"   비고: {line.note}{flag}")
        if c.transport_hint:
            out.append(f"   교통 키워드 분류: {c.transport_hint}")
        if c.blind_category:
            out.append(f"   내역만 본 분류(칸 이름 가림): {c.blind_category} — {c.blind_reason or ''}")
    return "\n".join(out)


class InspectLinesTool(BaseTool["JudgeState"]):
    name = "inspect_lines"
    description = (
        "신청건과 모든 항목, 각 항목의 도구 계산 결과(환율 적용일, 적용 환율, 계산 원화와 신청 금액 일치 여부, "
        "숙박 총·인정 박수와 비례 금액, 중복 영수증, 공휴일, 규칙 미정 비고, 교통 키워드 분류)를 한 번에 반환한다. "
        "판정 전에 반드시 먼저 호출한다."
    )
    parameters = INSPECT_LINES_PARAMS

    async def _execute(self, state: "JudgeState", **kwargs: Any) -> ToolResult:
        claim_id = kwargs.get("claim_id", "")
        if claim_id and claim_id != state.claim.claim_id:
            return ToolResult(content=f"이 판정의 신청건은 {state.claim.claim_id} 입니다. 그 ID로 다시 호출하세요.")
        state.tool_trace.append(self.name)
        return ToolResult(content=render_claim(state.claim, state.calcs), artifact=state.calcs)
