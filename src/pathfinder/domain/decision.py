"""결정적 판정 엔진: 결함 우선순위, 인정 금액, 신청건 판정 (CLAUDE.md 4장).

- rule_defect / rule_judgements: 규칙만으로 정한 기준 판정 (rules 모드, 검증자의 코드 재계산)
- compute_allowed: 판정(LLM 또는 코드)이 고른 결함 코드로 인정 금액과 판정을 계산한다.
  LLM은 금액을 만들지 않는다. 금액은 항상 이 함수가 LineCalc 로 계산한다.

우선순위는 정답 xlsx 수식과 같은 순서: D1 → D3 → D5 → D6 → D2 → D4.
"""

from __future__ import annotations

from pathfinder.domain.models import Claim, Decision, LineCalc, LineItem, LineJudgement
from pathfinder.domain.rules import Rules, load_rules

DEFECT_PRIORITY = ["D1", "D3", "D5", "D6", "D2", "D4"]
ZERO_CODES = {"D1", "D3", "D5", "D6"}


def pick_defect(codes: set[str]) -> str:
    """여러 결함이 겹치면 우선순위가 가장 높은 하나."""
    for code in DEFECT_PRIORITY:
        if code in codes:
            return code
    return ""


def line_findings(line: LineItem, calc: LineCalc, category: str, rules: Rules) -> set[str]:
    """한 줄에 해당하는 모든 결함 코드 (우선순위 적용 전)."""
    found: set[str] = set()
    if category not in rules.supported_items:
        found.add("D1")
    if not line.has_evidence:
        found.add("D3")
    if calc.duplicate:
        found.add("D5")
    if calc.holiday or calc.undecided_note:
        found.add("D6")
    is_lodging_excess = (
        category == "숙박비" and calc.nights_total is not None and (calc.nights_ok or 0) < calc.nights_total
    )
    if is_lodging_excess:
        if calc.prorated_krw is None or line.claimed_krw != calc.prorated_krw:
            found.add("D2")
    elif calc.correct_krw is None or line.claimed_krw != calc.correct_krw:
        found.add("D4")
    return found


def rule_defect(line: LineItem, calc: LineCalc, category: str, rules: Rules | None = None) -> str:
    return pick_defect(line_findings(line, calc, category, rules or load_rules()))


def _clause_for(code: str, calc: LineCalc, rules: Rules) -> list[str]:
    if code == "D6":
        return ["PF-R4"] if calc.holiday else ["PF-R3"]
    if code == "D5":
        return ["PF-R6"]
    return list(rules.defect_clauses.get(code, []))[:1]


def line_message(code: str, line: LineItem, calc: LineCalc, category: str, rules: Rules) -> str:
    """학생 안내 문구 (rules.yaml 템플릿). 숫자는 모두 LineCalc 에서 온다."""
    if code == "D1":
        return rules.message("unsupported", item=line.detail)
    if code == "D3":
        return rules.message("evidence", item=category)
    if code == "D5":
        return rules.message("duplicate", receipt=line.receipt_no)
    if code == "D6":
        if calc.holiday:
            return rules.message("undecided_holiday", date=calc.fx_date)
        return rules.message("undecided_note", note=line.note or calc.undecided_note)
    if code == "D2":
        return rules.message(
            "lodging", ok=calc.nights_ok, total=calc.nights_total,
            ok_from=calc.lodging_ok_from, ok_to=calc.lodging_ok_to,
        )
    if code == "D4":
        return rules.message(
            "amount", item=category, date=line.pay_date, rate=calc.fx_rate,
            correct=calc.correct_krw or 0, claimed=line.claimed_krw,
        )
    return ""


def rule_judgements(
    claim: Claim, calcs: dict[int, LineCalc], rules: Rules | None = None
) -> list[LineJudgement]:
    """규칙만으로 만든 항목 판정 (분류는 calc.category_hint)."""
    rules = rules or load_rules()
    out = []
    for line in claim.lines:
        calc = calcs[line.line_no]
        category = calc.category_hint or line.item
        code = rule_defect(line, calc, category, rules)
        out.append(
            LineJudgement(
                line_no=line.line_no,
                category=category,  # type: ignore[arg-type]
                defect_code=code,  # type: ignore[arg-type]
                clause_ids=_clause_for(code, calc, rules) if code else [],
                message=line_message(code, line, calc, category, rules),
                rationale=calc.category_basis or "",
            )
        )
    return out


def allowed_for_line(line: LineItem, calc: LineCalc, j: LineJudgement) -> int:
    """결함 코드 → 인정 금액. 승인·D2·D4 줄은 도구 계산값(숙박 초과 박이면 비례 금액)을 인정한다."""
    if j.defect_code in ZERO_CODES:
        return 0
    if j.category == "숙박비" and calc.prorated_krw is not None:
        return calc.prorated_krw
    # 환율 고시가 없는데 결함이 없다고 한 경우: 과지급을 막기 위해 0원 (검증자가 불일치로 잡는다)
    return calc.correct_krw if calc.correct_krw is not None else 0


def compute_allowed(
    claim: Claim,
    calcs: dict[int, LineCalc],
    judgements: list[LineJudgement],
    rules: Rules | None = None,
    summary: str = "",
) -> Decision:
    rules = rules or load_rules()
    by_no = {line.line_no: line for line in claim.lines}
    allowed = {j.line_no: allowed_for_line(by_no[j.line_no], calcs[j.line_no], j) for j in judgements}
    subtotal = sum(allowed.values())

    claim_defects: list[str] = []
    claim_msgs: list[str] = []
    if claim.schedule_changed and claim.reason_doc is False:
        claim_defects.append("D3")
        claim_msgs.append(rules.message("reason_doc"))
    total = subtotal
    if subtotal > rules.limit_krw:
        claim_defects.append("D5")
        claim_msgs.append(rules.message("limit", total=subtotal))
        total = rules.limit_krw

    line_codes = {j.defect_code for j in judgements if j.defect_code}
    if "D6" in line_codes:
        verdict = "담당자확인"
    elif line_codes or claim_defects:
        verdict = "정정요청"
    else:
        verdict = "승인"

    return Decision(
        claim_id=claim.claim_id,
        lines=judgements,
        allowed_krw=allowed,
        subtotal=subtotal,
        total=total,
        claim_level_defects=claim_defects,
        claim_level_messages=claim_msgs,
        verdict=verdict,  # type: ignore[arg-type]
        summary=summary,
    )


def rules_decide(claim: Claim, calcs: dict[int, LineCalc], rules: Rules | None = None) -> Decision:
    """rules 모드: LLM 없이 규칙만으로 판정."""
    rules = rules or load_rules()
    return compute_allowed(claim, calcs, rule_judgements(claim, calcs, rules), rules, summary="rules")


def escalation_decision(claim: Claim, calcs: dict[int, LineCalc], reason: str) -> Decision:
    """에이전트가 판정을 내지 못했을 때: 모든 항목을 D6(담당자확인)으로 넘긴다. 승인으로 새지 않게."""
    judgements = [
        LineJudgement(line_no=l.line_no, category="기타", defect_code="D6", clause_ids=[],
                      message="자동 판정에 실패해 담당자가 확인합니다.", rationale=reason)
        for l in claim.lines
    ]
    return compute_allowed(claim, calcs, judgements, summary=f"자동 판정 실패: {reason}")
