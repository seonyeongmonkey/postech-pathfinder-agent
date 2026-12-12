"""lec04_01 BaseAgent + lec07_02 AskUserQuestion 패턴: 접수 에이전트.

빠진 정보(결정적 점검 결과)를 학생에게 선택지로 묻고(HITL tool_call 모드로 멈춤), 답을 받으면
판정 에이전트에 넘길 메모를 남긴다.
"""

from __future__ import annotations

from typing_extensions import Self

from pathfinder.agents.intake.prompts import SYSTEM_PROMPT, build_user_prompt
from pathfinder.agents.intake.state import IntakeState
from pathfinder.agents.intake.tools import intake_tools
from pathfinder.core.base_agent import BaseAgent
from pathfinder.core.tool import BaseTool


class IntakeAgent(BaseAgent[IntakeState]):
    @classmethod
    async def setup(  # type: ignore[override]
        cls, state: IntakeState, tools: list[BaseTool] | None = None, max_iterations: int = 6
    ) -> Self:
        self = await super().setup()
        self.state = state
        self.tools = tools or intake_tools()
        self.max_iterations = max_iterations
        if not self.state.messages:
            self.state.messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": build_user_prompt(state.claim_id, state.issues)},
            ]
        self._initialized = True
        return self

    def _should_stop(self) -> bool:
        if self.state.finished:
            return True
        return super()._should_stop()
