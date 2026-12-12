"""lec04_02 도구 패턴: 판정 제출 (submit_decision).

LLM은 항목별 분류·결함 코드·조항·안내 문구만 낸다. 금액 필드는 받지 않는다.
인정 금액과 신청건 판정은 decision.compute_allowed 가 결함 코드와 LineCalc 로 계산한다.
입력이 잘못되면(항목 누락·중복, 결함인데 조항 없음 등) 오류를 돌려주고 다시 제출하게 한다.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pathfinder.core.tool import BaseTool, ToolResult
from pathfinder.domain.decision import compute_allowed
from pathfinder.domain.models import LineJudgement
from pathfinder.tools.schemas import SUBMIT_DECISION_PARAMS, SubmitDecisionInput

if TYPE_CHECKING:
    from pathfinder.agents.judge.state import JudgeState


def validate_lines(inp: SubmitDecisionInput, expected: set[int]) -> list[str]:
    errors = []
    seen = [j.line_no for j in inp.lines]
    if missing := sorted(expected - set(seen)):
        errors.append(f"빠진 항목 번호: {missing}")
    if extra := sorted(set(seen) - expected):
        errors.append(f"없는 항목 번호: {extra}")
    if dup := sorted({n for n in seen if seen.count(n) > 1}):
        errors.append(f"두 번 이상 낸 항목 번호: {dup}")
    for j in inp.lines:
        if j.defect_code and not j.clause_ids:
            errors.append(f"#{j.line_no}: 결함 {j.defect_code} 의 근거 조항(clause_ids)이 없습니다.")
        if j.defect_code and not j.message.strip():
            errors.append(f"#{j.line_no}: 결함 {j.defect_code} 의 학생 안내 문구(message)가 없습니다.")
    return errors


class SubmitDecisionTool(BaseTool["JudgeState"]):
    name = "submit_decision"
    description = (
        "최종 판정을 제출한다. 모든 항목에 대해 내역으로 판단한 실제 항목(category), 우선순위로 고른 결함 코드 하나, "
        "근거 조항 ID, 학생 안내 문구, 판단 근거를 낸다. 금액은 넣지 않는다. 인정 금액과 판정(승인·정정요청·담당자확인)은 "
        "시스템이 계산해 돌려준다."
    )
    parameters = SUBMIT_DECISION_PARAMS

    async def _execute(self, state: "JudgeState", **kwargs: Any) -> ToolResult:
        kwargs.pop("tool_call_id", None)
        state.tool_trace.append(self.name)
        try:
            inp = SubmitDecisionInput.model_validate(kwargs)
            judgements = [LineJudgement(**j.model_dump()) for j in inp.lines]
        except Exception as e:  # noqa: BLE001
            return ToolResult(content=f"제출 형식 오류, 고쳐서 다시 제출하세요: {e}")
        errors = validate_lines(inp, {line.line_no for line in state.claim.lines})
        if errors:
            return ToolResult(content="제출 오류, 고쳐서 다시 제출하세요:\n" + "\n".join(errors))

        judgements.sort(key=lambda j: j.line_no)
        decision = compute_allowed(state.claim, state.calcs, judgements, summary=inp.summary)
        state.decision = decision
        amounts = ", ".join(f"#{k} {v:,}원" for k, v in sorted(decision.allowed_krw.items()))
        return ToolResult(
            content=(
                f"제출 완료. 판정: {decision.verdict}. 인정 금액(시스템 계산): {amounts}. "
                f"인정 총액 {decision.total:,}원. 신청건 단위 결함: {decision.claim_level_defects or '없음'}."
            ),
            artifact=decision,
        )
