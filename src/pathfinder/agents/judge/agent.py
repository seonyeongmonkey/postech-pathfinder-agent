"""lec04_01 BaseAgent 패턴: 판정 에이전트(ReAct). inspect_lines → (search_rules/search_cases) → submit_decision.

    state = JudgeState(claim=claim, calcs=calcs)
    agent = await JudgeAgent.setup(state=state)
    await agent.run()
    state.decision  # Decision (금액·판정은 시스템이 계산)
"""

from __future__ import annotations

import os
from typing import Any

from typing_extensions import Self

from pathfinder.agents.judge.prompts import build_feedback_prompt, build_system_prompt, build_user_prompt
from pathfinder.agents.judge.state import JudgeState
from pathfinder.agents.judge.tools import judge_tools
from pathfinder.core.base_agent import BaseAgent
from pathfinder.core.tool import BaseTool
from pathfinder.domain.models import Claim, LineCalc
from pathfinder.llm.cache import apply_cache_control_blocks
from pathfinder.llm.observability import observe
from pathfinder.tools.blind_classify import add_blind_categories

DEFAULT_MAX_ITERATIONS = 6


def blind_enabled() -> bool:
    """칸 가림 분류 켜기/끄기 (비교 실험용). PF_BLIND=0 이면 끈다."""
    return os.environ.get("PF_BLIND", "1") != "0"


class JudgeAgent(BaseAgent[JudgeState]):
    @classmethod
    async def setup(  # type: ignore[override]
        cls,
        state: JudgeState,
        tools: list[BaseTool] | None = None,
        max_iterations: int = DEFAULT_MAX_ITERATIONS,
    ) -> Self:
        self = await super().setup()
        self.state = state
        self.tools = tools or judge_tools()
        self.max_iterations = max_iterations
        if blind_enabled():
            await add_blind_categories(self.state.claim, self.state.calcs)
        if not self.state.messages:
            self.state.messages = [
                {"role": "system", "content": build_system_prompt()},
                {"role": "user", "content": build_user_prompt(state.claim.claim_id, state.intake_notes, len(state.cases))},
            ]
        self._initialized = True
        return self

    def _should_stop(self) -> bool:
        if self.state.decision is not None:
            return True
        return super()._should_stop()

    async def _hook_pre_llm_call(self) -> list[Any]:
        messages = await super()._hook_pre_llm_call()
        if "claude" in self.model.lower():
            messages = apply_cache_control_blocks(messages)  # 규칙 원문이 든 시스템 프롬프트 캐시
        return messages

    def add_feedback(self, feedback: str) -> None:
        """M3 재판정: 직전 판정을 지우고 검증자 피드백을 넣어 다시 돌린다."""
        self.state.attempt += 1
        self.state.feedback = feedback
        self.state.decision = None
        self.state.iteration_count = 0
        self._append_message({"role": "user", "content": build_feedback_prompt(feedback, self.state.attempt)})


@observe(name="judge_claim", capture_input=False, capture_output=False)
async def judge_claim(
    claim: Claim,
    calcs: dict[int, LineCalc],
    model: str | None = None,
    cases: list[dict[str, Any]] | None = None,
) -> JudgeState:
    """신청건 하나를 판정한다. 반복 초과 등으로 제출하지 못하면 state.decision 은 None."""
    kwargs: dict[str, Any] = {"claim": claim, "calcs": calcs, "cases": cases or []}
    if model:
        kwargs["model"] = model
    state = JudgeState(**kwargs)
    agent = await JudgeAgent.setup(state=state)
    await agent.run()
    return state
