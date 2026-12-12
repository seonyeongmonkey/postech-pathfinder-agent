"""lec06_01 OrchestratorState 패턴: 단계 enum 과 오케스트레이터 상태."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import Field

from pathfinder.agents.intake.state import IntakeState
from pathfinder.agents.reporter.templates import Mail
from pathfinder.core.state import BaseAgentState
from pathfinder.domain.models import Claim, Decision, LineCalc


class Phase(str, Enum):
    INTAKE = "intake"
    JUDGE = "judge"
    VERIFY = "verify"
    REJUDGE = "rejudge"
    REVIEW_HITL = "review_hitl"
    MAIL_HITL = "mail_hitl"
    REPORT = "report"
    COMPLETE = "complete"


class OrchestratorState(BaseAgentState):
    run_id: str
    claim: Claim
    calcs: dict[int, LineCalc]
    student_key: str | None = None
    report_total: int | None = None            # 활동보고서 소요비용 합계 (M5 파서가 채움)
    phase: Phase = Phase.INTAKE
    phase_log: list[str] = Field(default_factory=list)
    intake: IntakeState | None = None
    intake_notes: str | None = None
    prior_receipts: list[dict] = Field(default_factory=list)   # 다른 신청에서 이미 청구된 영수증
    first_decision: Decision | None = None
    draft: Decision | None = None              # 검증까지 마친 판정 초안
    verifications: list[dict[str, Any]] = Field(default_factory=list)
    judge_tool_trace: list[str] = Field(default_factory=list)
    cases_offered: int = 0                     # 판정 에이전트에 준 과거 사례 수
    escalated: bool = False
    draft_decision_id: int | None = None
    staff_response: dict[str, Any] | None = None
    final: Decision | None = None              # 담당자 결정 반영 후 최종
    report: dict[str, str] = Field(default_factory=dict)
    error: str | None = None
    # M5: 재제출, 메일 승인, 발송함
    previous_run_id: str | None = None         # 재제출이면 지난 실행
    resubmission: list[dict] = Field(default_factory=list)   # 지난번 지적사항 처리 결과
    mail: Mail | None = None                   # 학생 메일 초안 (담당자 승인 전)
    mail_approved: bool = False
    mail_response: dict[str, Any] | None = None
    outbox_id: int | None = None
    status: str = ""                           # 정산 완료(입금 예정) / 보완 대기
