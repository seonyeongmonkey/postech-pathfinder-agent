"""lec05 구성(state.py): 판정 에이전트 상태."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from pathfinder.core.state import BaseAgentState
from pathfinder.domain.models import Claim, Decision, LineCalc


class JudgeState(BaseAgentState):
    claim: Claim
    calcs: dict[int, LineCalc]                # 도구 계산값 (inspect_lines 가 LLM에 보여 준다)
    decision: Decision | None = None          # submit_decision 이 채운다
    feedback: str | None = None               # 검증자 피드백 (M3 재판정)
    attempt: int = 1
    intake_notes: str | None = None           # 접수 단계에서 학생에게 받은 답 (M4)
    cases: list[dict[str, Any]] = Field(default_factory=list)  # 사례 메모리 (M4 에서 SQLite 로)
    tool_trace: list[str] = Field(default_factory=list)        # 호출한 도구 순서 (분석용)
