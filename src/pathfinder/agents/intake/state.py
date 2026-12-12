"""lec05 구성(state.py): 접수 에이전트 상태."""

from __future__ import annotations

from pydantic import Field

from pathfinder.agents.intake.checks import IntakeIssue
from pathfinder.core.state import BaseAgentState


class IntakeState(BaseAgentState):
    claim_id: str
    issues: list[IntakeIssue]
    answers: list[dict] = Field(default_factory=list)   # [{question, answer}]
    notes: str | None = None                            # 판정 에이전트에 넘길 접수 메모
    finished: bool = False
