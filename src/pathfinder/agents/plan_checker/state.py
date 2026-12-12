"""lec05 구성(state.py): 계획서 심사 보조 에이전트 상태."""

from __future__ import annotations

from pydantic import Field

from pathfinder.agents.plan_checker.schemas import PlanReview
from pathfinder.core.state import BaseAgentState
from pathfinder.domain.models import Plan, PlanCalc


class PlanReviewState(BaseAgentState):
    plan: Plan
    calc: PlanCalc
    review: PlanReview | None = None
    tool_trace: list[str] = Field(default_factory=list)
    web_results: dict[str, dict] = Field(default_factory=dict)   # W1.. → {title, url, snippet}
