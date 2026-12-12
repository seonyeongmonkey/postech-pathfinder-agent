"""lec05 평가자 루프 패턴: 판정 → 검증 → (실패 시 피드백으로 재판정, 최대 2회) → 그래도 실패면 담당자확인.

M4 에서 SettlementOrchestrator 의 JUDGE → VERIFY → REJUDGE 단계가 이 함수를 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pathfinder.agents.judge.agent import JudgeAgent
from pathfinder.agents.judge.state import JudgeState
from pathfinder.agents.verifier.evaluator import ClaimVerifier
from pathfinder.agents.verifier.schemas import VerificationResult
from pathfinder.core.base_agent import MaxIterationError
from pathfinder.domain.models import Claim, Decision, LineCalc
from pathfinder.llm.observability import observe

MAX_REJUDGE = 2


@dataclass
class LoopResult:
    decision: Decision | None
    state: JudgeState
    verifications: list[VerificationResult] = field(default_factory=list)
    escalated: bool = False            # 재판정 후에도 실패 → 담당자확인
    first_decision: Decision | None = None   # 검증 전 첫 판정 (B 조건과 비교용)
    error: str | None = None

    @property
    def rejudges(self) -> int:
        return max(0, len(self.verifications) - 1)


def escalate(decision: Decision, reason: str) -> Decision:
    return decision.model_copy(update={
        "verdict": "담당자확인",
        "summary": f"[검증 실패로 담당자확인] {reason}\n{decision.summary}",
    })


@observe(name="judge_with_verification", capture_input=False, capture_output=False)
async def judge_with_verification(
    claim: Claim,
    calcs: dict[int, LineCalc],
    verifier: ClaimVerifier,
    model: str | None = None,
    cases: list[dict[str, Any]] | None = None,
    max_rejudge: int = MAX_REJUDGE,
    intake_notes: str | None = None,
) -> LoopResult:
    kwargs: dict[str, Any] = {"claim": claim, "calcs": calcs, "cases": cases or [], "intake_notes": intake_notes}
    if model:
        kwargs["model"] = model
    state = JudgeState(**kwargs)
    agent = await JudgeAgent.setup(state=state)
    result = LoopResult(decision=None, state=state)
    try:
        await agent.run()
    except MaxIterationError as e:
        result.error = str(e)
        return result
    result.first_decision = state.decision

    for attempt in range(max_rejudge + 1):
        if state.decision is None:
            result.error = "submit_decision 없음"
            return result
        v = await verifier.evaluate(claim, calcs, state.decision)
        result.verifications.append(v)
        if v.passed:
            result.decision = state.decision
            return result
        if attempt == max_rejudge:
            break
        agent.add_feedback(v.feedback)
        try:
            await agent.run()
        except MaxIterationError as e:
            result.error = str(e)
            break

    last = result.verifications[-1]
    result.escalated = True
    base = state.decision or result.first_decision
    result.decision = escalate(base, f"검증 점수 {last.score:.3f}, 하드 실패 {last.hard_fail}") if base else None
    return result
