"""lec06_01 OrchestratorAgent + lec06_02 HITL 패턴: 계획서 심사 보조 흐름 (PlanOrchestrator).

    orch = await PlanOrchestrator.setup(plan=plan, store=store)
    await orch.run()                       # 담당자 심사에서 멈춘다
    await orch.resume({"action": "approve", "comment": "..."})

PLAN_REVIEW → STAFF_HITL → COMPLETE

계획서 승인은 담당자의 심사다(심사 기준 비공개). 에이전트는 담당자용 요약과 확인할 점만 내고 승인 여부를 권하지 않는다.
담당자 결정: approve(승인) | reject(반려) | hold(보류, 학생에게 확인 필요).
승인했고 소요예산에 미지원 항목이 있으면, 심사 화면에 함께 보여 준 정정 메일 초안이 승인과 함께 발송함에 들어간다.
mail_body 를 주면 고친 본문으로 보낸다. 반려·보류 안내는 담당자가 직접 쓴다.
"""

from __future__ import annotations

import uuid
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field
from typing_extensions import Self

from pathfinder.agents.plan_checker.agent import PlanReviewAgent
from pathfinder.agents.plan_checker.schemas import PlanReview
from pathfinder.agents.plan_checker.state import PlanReviewState
from pathfinder.agents.reporter.templates import Mail, plan_correction_mail, plan_staff_brief
from pathfinder.core.base_agent import BaseAgent
from pathfinder.core.hitl import HITLData
from pathfinder.core.state import BaseAgentState
from pathfinder.domain.models import Plan, PlanCalc
from pathfinder.memory.store import Store
from pathfinder.tools.plan_checks import ConferenceRegistry, compute_plan_calc, plan_flags

PLAN_STAFF_REVIEW = "plan_staff_review"


class PlanPhase(str, Enum):
    PLAN_REVIEW = "plan_review"
    STAFF_HITL = "staff_hitl"
    COMPLETE = "complete"


class PlanStaffResponse(BaseModel):
    action: Literal["approve", "reject", "hold"]
    comment: str = ""
    mail_body: str | None = None


class PlanFlowState(BaseAgentState):
    run_id: str
    plan: Plan
    calc: PlanCalc
    flags: list[str] = Field(default_factory=list)
    phase: PlanPhase = PlanPhase.PLAN_REVIEW
    phase_log: list[str] = Field(default_factory=list)
    review: PlanReview | None = None
    tool_trace: list[str] = Field(default_factory=list)
    mail: Mail | None = None
    staff_response: dict[str, Any] | None = None
    decision: str = ""                 # 승인 / 반려 / 보류
    outbox_id: int | None = None


class PlanOrchestrator(BaseAgent[PlanFlowState]):
    store: Store

    @classmethod
    async def setup(cls, plan: Plan | None = None, store: Store | None = None,  # type: ignore[override]
                    state: PlanFlowState | None = None, registry: ConferenceRegistry | None = None,
                    review_fn: Any = None, max_iterations: int = 10) -> Self:
        self = await super().setup()
        self.store = store or Store()
        self.tools = []
        self.max_iterations = max_iterations
        self.review_fn = review_fn or _llm_review
        if state is None:
            assert plan is not None
            calc = compute_plan_calc(plan, registry)
            state = PlanFlowState(run_id=f"{plan.plan_id}-{uuid.uuid4().hex[:8]}", plan=plan, calc=calc,
                                  flags=plan_flags(plan, calc), phase_log=[PlanPhase.PLAN_REVIEW.value])
        self.state = state
        self._initialized = True
        self._save()
        return self

    @classmethod
    async def load(cls, run_id: str, store: Store, **kw: Any) -> Self:
        return await cls.setup(state=PlanFlowState.model_validate(store.load_run(run_id)), store=store, **kw)

    def _should_stop(self) -> bool:
        return self.state.phase == PlanPhase.COMPLETE or super()._should_stop()

    async def _execute_single_step(self) -> None:
        await {PlanPhase.PLAN_REVIEW: self._review, PlanPhase.STAFF_HITL: self._staff}[self.state.phase]()
        self._save()

    def _save(self) -> None:
        self.store.save_run(self.state.run_id, self.state.model_dump(mode="json"), mode="plan",
                            model_judge=self.state.model)

    def _goto(self, phase: PlanPhase) -> None:
        self.state.phase = phase
        self.state.phase_log.append(phase.value)

    async def _review(self) -> None:
        s = self.state
        r = await self.review_fn(s.plan, s.calc, s.model)
        s.review, s.tool_trace = r.review, list(r.tool_trace)
        s.calc = r.calc                       # 웹 검색으로 기록된 학회 정보 반영
        s.flags = plan_flags(s.plan, s.calc)
        for k in ("llm_calls", "prompt_tokens", "completion_tokens", "cost_usd"):
            s.usage[k] = s.usage.get(k, 0) + (r.usage.get(k, 0) or 0)
        if s.calc.unsupported_rows:
            s.mail = plan_correction_mail(s.plan, s.calc, s.review)
        self._goto(PlanPhase.STAFF_HITL)

    async def _staff(self) -> None:
        s = self.state
        if s.staff_response is None:
            s.hitl_interrupts = [HITLData(
                mode="tool_result", tool_name=PLAN_STAFF_REVIEW, tool_call_id=f"{s.run_id}-plan",
                payload={
                    "plan_id": s.plan.plan_id,
                    "reason": "계획서 심사(승인 여부)는 담당자가 정합니다. 아래는 심사 전 참고용 요약입니다.",
                    "brief": plan_staff_brief(s.plan, s.calc, s.review, s.flags),
                    "flags": s.flags,
                    "major_fit": s.review.major_fit if s.review else None,
                    "mail_draft_if_approved": s.mail.model_dump() if s.mail else None,
                    "expected_response": {"action": "approve|reject|hold", "comment": "",
                                          "mail_body": "(선택) 정정 메일 본문을 고쳐서 승인"},
                },
            )]
            return
        resp = PlanStaffResponse.model_validate(s.staff_response)
        s.decision = {"approve": "승인", "reject": "반려", "hold": "보류"}[resp.action]
        self.store.save_plan_review(s.plan.plan_id, s.run_id, resp.action, resp.comment,
                                    s.review.model_dump() if s.review else None)
        if resp.action == "approve" and s.mail is not None:
            if resp.mail_body:
                s.mail.body = resp.mail_body
            s.outbox_id = self.store.save_mail(s.plan.plan_id, s.run_id, s.mail.kind, s.mail.to_name,
                                               s.mail.subject, s.mail.body, resp.comment)
        self._goto(PlanPhase.COMPLETE)

    async def resume(self, response: dict[str, Any]) -> None:
        if not self.state.hitl_interrupts:
            raise RuntimeError("재개할 HITL 중단이 없습니다.")
        PlanStaffResponse.model_validate(response)
        self.state.staff_response = response
        self.state.hitl_interrupts = []
        self.state.iteration_count = 0
        self._save()
        await self.run()


async def _llm_review(plan: Plan, calc: PlanCalc, model: str) -> PlanReviewState:
    st = PlanReviewState(plan=plan, calc=calc, model=model)
    agent = await PlanReviewAgent.setup(state=st)
    try:
        await agent.run()
    except Exception as e:  # noqa: BLE001 — 요약 실패해도 담당자 심사는 진행 (코드 확인 사항은 있음)
        st.review = None
        st.tool_trace.append(f"error: {e}")
    return st
