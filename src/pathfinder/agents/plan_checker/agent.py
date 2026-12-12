"""lec04_01 BaseAgent 패턴: 계획서 심사 보조 에이전트. inspect_plan → (lookup_conference) → submit_plan_review.

계획서 승인은 담당자의 심사다. 이 에이전트는 승인 여부를 정하지 않고 담당자용 요약과 확인할 점만 낸다.
"""

from __future__ import annotations

from typing_extensions import Self

from pathfinder.agents.plan_checker.prompts import build_system_prompt, build_user_prompt
from pathfinder.agents.plan_checker.state import PlanReviewState
from pathfinder.agents.plan_checker.tools import plan_tools
from pathfinder.core.base_agent import BaseAgent
from pathfinder.core.tool import BaseTool


class PlanReviewAgent(BaseAgent[PlanReviewState]):
    @classmethod
    async def setup(cls, state: PlanReviewState, tools: list[BaseTool] | None = None,  # type: ignore[override]
                    max_iterations: int = 6) -> Self:
        self = await super().setup()
        self.state = state
        self.tools = tools or plan_tools()
        self.max_iterations = max_iterations
        if not self.state.messages:
            self.state.messages = [
                {"role": "system", "content": build_system_prompt()},
                {"role": "user", "content": build_user_prompt(state.plan.plan_id)},
            ]
        self._initialized = True
        return self

    def _should_stop(self) -> bool:
        if self.state.review is not None:
            return True
        return super()._should_stop()
