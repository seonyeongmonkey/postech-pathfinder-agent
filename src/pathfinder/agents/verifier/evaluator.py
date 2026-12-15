"""lec05 OutlineEvaluator / lec08_03 EnhancedOutlineEvaluator 패턴: ClaimVerifier.evaluate → VerificationResult.

score = 0.7 × 코드 검증 + 0.3 × LLM 루브릭((평균−1)/4)
passed = score ≥ threshold 이고 하드 실패 없음이고 코드 검증 불일치 없음(fail_on_code_issue, 기본값)
하드 실패: 판정이 '승인'인데 코드 재계산의 판정·인정 총액과 다르거나, 규칙이 미지원으로 확실히 본 줄을 지원으로 분류 (점수와 상관없이 실패)

코드 검증 항목 (2026-12-13 개정: 자유 서술 세트에서 규칙 분류를 기준으로 삼은 검증자가 맞는 판정을
규칙의 틀린 분류로 끌어당겼다. eval/reports/freetext_summary.md)
- 분류: 규칙 분류는 칸 이름·키워드 기반이라 기준값(게이지)으로 믿을 수 없다. 그래서 비대칭으로 본다.
  · LLM이 지원 항목으로, 규칙이 미지원으로 확실히 본 줄 → 불일치(재판정). 잘못된 승인(과지급)을 막는다.
  · LLM이 미지원으로, 규칙이 지원으로 본 줄 → 재판정하지 않고 '분류 확인 필요'로 담당자에게 표시.
  규칙이 내역으로 정하지 못한 줄은 보지 않는다(루브릭에 맡긴다).
- 결함 코드: LLM이 고른 분류를 그대로 두고 규칙으로 결함 코드를 다시 계산해 같은가.
- 판정: LLM이 고른 분류로 규칙 재계산한 판정·인정 총액과 같은가(분류는 위에서 따로 본다).
"""

from __future__ import annotations

import json
import re

from pathfinder.agents.verifier.prompts import build_rubric_prompt
from pathfinder.agents.verifier.schemas import (
    RUBRIC_CRITERIA,
    CodeIssue,
    CriterionScore,
    RubricResult,
    VerificationResult,
)
from pathfinder.domain.decision import _clause_for, compute_allowed, line_findings, pick_defect
from pathfinder.domain.models import Claim, Decision, LineCalc, LineItem
from pathfinder.domain.rules import Rules, load_rules
from pathfinder.llm.model_selector import ModelSelector, TaskType
from pathfinder.llm.observability import observe
from pathfinder.llm.router import get_router
from pathfinder.tools.inspect_lines import render_claim

CODE_WEIGHT = 0.7
DEFAULT_THRESHOLD = 0.7
UNSURE_BASIS = ("내역으로 분류 불가", "국내 구간 키워드 없음")


def _explain(code: str, line: LineItem, calc: LineCalc, category: str, rules: Rules) -> str:
    """규칙 재계산 결과가 왜 그 코드인지 도구 값으로 설명한다."""
    if code == "D1":
        return f"분류 '{category}'는 지원 항목이 아님"
    if code == "D3":
        return "증빙 N"
    if code == "D5":
        return "같은 신청에서 이 영수증 번호의 두 번째 이후 항목"
    if code == "D6":
        return "환율 적용일이 공휴일" if calc.holiday else f"비고에 규칙 미정 키워드 '{calc.undecided_note}'"
    if code == "D2":
        return f"인정 {calc.nights_ok}박/총 {calc.nights_total}박, 비례 금액 {calc.prorated_krw:,}원 ≠ 신청 {line.claimed_krw:,}원"
    if code == "D4":
        return f"계산 원화 {calc.correct_krw:,}원 ≠ 신청 {line.claimed_krw:,}원" if calc.correct_krw is not None else "계산 원화 없음"
    parts = [f"증빙 {'Y' if line.has_evidence else 'N'}", f"중복 {'Y' if calc.duplicate else 'N'}"]
    if calc.prorated_krw is not None:
        parts.append(f"비례 금액 {calc.prorated_krw:,}원 = 신청 금액")
    elif calc.correct_krw is not None:
        parts.append(f"계산 원화 {calc.correct_krw:,}원 = 신청 금액")
    return "결함 조건 없음 (" + ", ".join(parts) + ")"


def _reference(claim: Claim, calcs: dict[int, LineCalc], decision: Decision, rules: Rules) -> Decision:
    """LLM이 고른 분류를 그대로 두고, 결함 코드·인정 금액·판정을 규칙으로 다시 계산한다."""
    by_no = {l.line_no: l for l in claim.lines}
    judg = []
    for j in decision.lines:
        code = pick_defect(line_findings(by_no[j.line_no], calcs[j.line_no], j.category, rules))
        judg.append(j.model_copy(update={"defect_code": code,
                                         "clause_ids": _clause_for(code, calcs[j.line_no], rules) if code else []}))
    return compute_allowed(claim, calcs, judg, rules)


def _category_checks(
    claim: Claim, calcs: dict[int, LineCalc], decision: Decision, rules: Rules
) -> tuple[int, list[CodeIssue], list[CodeIssue]]:
    """(검사 수, 불일치, 담당자 표시). 규칙 분류가 확실한 줄만 본다."""
    by_no = {l.line_no: l for l in claim.lines}
    checks, issues, flags = 0, [], []
    for j in decision.lines:
        line, calc = by_no[j.line_no], calcs[j.line_no]
        hint = calc.category_hint or line.item
        llm_ok, rule_ok = j.category in rules.supported_items, hint in rules.supported_items
        unsure = (calc.category_basis or "").startswith(UNSURE_BASIS)
        reason = f"규칙 분류 근거: {calc.category_basis} (내역 '{line.detail}')"
        if rule_ok and not llm_ok and not unsure:
            flags.append(CodeIssue(line_no=j.line_no, kind="분류 확인 필요", submitted=j.category, expected=hint,
                                   reason=reason + ". 판정은 내역 기준 분류를 따랐습니다."))
        blind = calc.blind_category if line.claimed_krw >= 0 else None
        if blind:
            # 칸 가림 분류(내역만 본 LLM 분류)가 있으면 그것을 분류 기준으로 삼는다 (2026-12-16).
            # 규칙 분류는 칸 이름을 믿어 자유 서술에서 틀리고, 칸 가림 분류는 두 세트 592줄 중 589줄이 정답과 같았다(틀린 3줄은 환불).
            # 환불 줄은 칸 가림 분류를 쓰지 않고 아래 규칙 기준으로 본다.
            checks += 1
            if llm_ok != (blind in rules.supported_items):
                issues.append(CodeIssue(
                    line_no=j.line_no, kind="분류" if llm_ok else "분류(칸 가림)", submitted=j.category, expected=blind,
                    reason=(f"칸 이름을 가리고 내역 '{line.detail}'만 보면 '{blind}'입니다({calc.blind_reason or ''}). "
                            "칸 이름은 학생이 고른 것이므로 근거가 아닙니다. 내역을 다시 읽고 분류와 결함 코드를 함께 고치십시오"),
                ))
            continue
        if unsure:
            continue
        if llm_ok and not rule_ok:
            checks += 1
            issues.append(CodeIssue(line_no=j.line_no, kind="분류", submitted=j.category, expected=hint, reason=reason))
        elif llm_ok == rule_ok:
            checks += 1
    return checks, issues, flags


def code_check(
    claim: Claim, calcs: dict[int, LineCalc], decision: Decision, rules: Rules | None = None
) -> tuple[float, bool, list[CodeIssue]]:
    """(code_score, hard_fail, issues). LLM 없이 결정적으로 계산한다."""
    rules = rules or load_rules()
    ref = _reference(claim, calcs, decision, rules)
    by_no = {l.line_no: l for l in claim.lines}
    checks, issues, _ = _category_checks(claim, calcs, decision, rules)
    ok = checks - len(issues)
    for j in decision.lines:
        line, calc = by_no[j.line_no], calcs[j.line_no]
        checks += 1
        expected = pick_defect(line_findings(line, calc, j.category, rules))
        if j.defect_code == expected:
            ok += 1
        else:
            reason = _explain(expected, line, calc, j.category, rules)
            if j.defect_code == "D1" and j.category in rules.supported_items:
                # 분류와 D1이 서로 맞지 않음: 어느 쪽이 틀렸는지는 코드가 모른다. 내역을 다시 읽게 한다.
                reason = (f"분류 '{j.category}'(지원 항목)와 D1(미지원)이 서로 맞지 않습니다. 내역 '{line.detail}'을 다시 읽고, "
                          "미지원이면 분류를 미지원 항목(식비·현지교통비·비자수수료·기타)으로 바꾸고, 지원 항목이 맞으면 D1을 지우십시오")
            issues.append(CodeIssue(
                line_no=j.line_no, kind="결함 코드", submitted=j.defect_code, expected=expected, reason=reason,
            ))
    checks += 1
    if decision.verdict == ref.verdict:
        ok += 1
    else:
        issues.append(CodeIssue(line_no=None, kind="판정", submitted=decision.verdict, expected=ref.verdict,
                                reason="제출한 분류로 규칙 재계산한 판정과 다름"))
    lenient = any(i.kind == "분류" for i in issues)
    hard_fail = decision.verdict == "승인" and (ref.verdict != "승인" or decision.total != ref.total or lenient)
    return (ok / checks if checks else 1.0), hard_fail, issues


def category_flags(claim: Claim, calcs: dict[int, LineCalc], decision: Decision, rules: Rules | None = None) -> list[CodeIssue]:
    """재판정은 하지 않고 담당자에게 보일 분류 확인 표시."""
    return _category_checks(claim, calcs, decision, rules or load_rules())[2]


class ClaimVerifier:
    def __init__(
        self,
        model: str | None = None,
        threshold: float = DEFAULT_THRESHOLD,
        use_llm: bool = True,
        fail_on_code_issue: bool = True,
    ):
        """fail_on_code_issue: 기본 True(2026-12-13 결정). 코드 검증 불일치가 하나라도 있으면 점수와 상관없이 실패.
        False 는 처음 PRD 규칙(점수 임계값 + 승인 하드 실패만)으로, 비교 실험용으로 남긴다."""
        self.model = model or ModelSelector().select(TaskType.EVALUATION).model
        self.threshold = threshold
        self.use_llm = use_llm
        self.fail_on_code_issue = fail_on_code_issue

    async def _rubric(self, claim: Claim, calcs: dict[int, LineCalc], decision: Decision) -> tuple[RubricResult, dict]:
        prompt = build_rubric_prompt(render_claim(claim, calcs), decision)
        last: Exception | None = None
        for _ in range(3):
            try:
                resp = await get_router().acompletion(
                    model=self.model,
                    messages=[{"role": "user", "content": prompt}],
                    response_format=RubricResult,
                    temperature=0.0,
                    max_tokens=ModelSelector().select(TaskType.EVALUATION).max_tokens,
                )
                content = resp.choices[0].message.content or ""
                m = re.search(r"```json\s*(.*?)\s*```", content, re.DOTALL)
                parsed = RubricResult(**json.loads(m.group(1) if m else content))
                usage = {
                    "llm_calls": 1,
                    "prompt_tokens": getattr(resp.usage, "prompt_tokens", 0) or 0,
                    "completion_tokens": getattr(resp.usage, "completion_tokens", 0) or 0,
                    "cost_usd": float((resp._hidden_params or {}).get("response_cost") or 0.0),
                    "models": {getattr(resp, "model", "unknown"): 1},
                }
                return parsed, usage
            except Exception as e:  # noqa: BLE001
                last = e
        raise RuntimeError(f"루브릭 응답 실패: {last}") from last

    @observe(name="verify_claim", capture_input=False, capture_output=False)
    async def evaluate(self, claim: Claim, calcs: dict[int, LineCalc], decision: Decision) -> VerificationResult:
        code_score, hard_fail, issues = code_check(claim, calcs, decision)
        rubric: dict[str, CriterionScore] = {}
        rubric_norm: float | None = None
        rubric_feedback: list[str] = []
        usage: dict = {}
        if self.use_llm:
            try:
                r, usage = await self._rubric(claim, calcs, decision)
                rubric = {k: getattr(r, k) for k in RUBRIC_CRITERIA}
                mean = sum(s.score for s in rubric.values()) / len(rubric)
                rubric_norm = (mean - 1) / 4
                rubric_feedback = r.prioritized_feedback
            except Exception as e:  # noqa: BLE001 — 루브릭이 실패하면 코드 검증만으로 점수를 낸다
                rubric_feedback = [f"(루브릭 실패: {e})"]
        score = code_score if rubric_norm is None else CODE_WEIGHT * code_score + (1 - CODE_WEIGHT) * rubric_norm
        passed = score >= self.threshold and not hard_fail and not (self.fail_on_code_issue and issues)
        return VerificationResult(
            code_score=code_score, rubric=rubric, rubric_norm=rubric_norm, score=score,
            hard_fail=hard_fail, passed=passed,
            feedback=build_feedback(issues, rubric_feedback, hard_fail),
            code_issues=issues, rubric_feedback=rubric_feedback, usage=usage,
            category_flags=category_flags(claim, calcs, decision),
        )


def build_feedback(issues: list[CodeIssue], rubric_feedback: list[str], hard_fail: bool) -> str:
    out = []
    if hard_fail:
        out.append("[하드 실패] 승인으로 판정했지만 도구 계산 기준으로는 승인이 아닙니다(또는 인정 총액이 다릅니다).")
    if issues:
        out.append("[코드 검증 불일치]")
        out += [f"- {i.text()}" for i in issues]
    if rubric_feedback:
        out.append("[루브릭 의견]")
        out += [f"- {f}" for f in rubric_feedback]
    return "\n".join(out) or "문제 없음"
