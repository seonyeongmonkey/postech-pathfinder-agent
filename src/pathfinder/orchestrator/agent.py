"""lec06_01 OrchestratorAgent + lec06_02 HITL 패턴: SettlementOrchestrator.

    orch = await SettlementOrchestrator.setup(claim=claim, fx=fx, store=store)
    await orch.run()                      # HITL 이 필요하면 멈춘다 (state.hitl_interrupts)
    await orch.resume({...})              # 학생 답 또는 담당자 응답으로 재개
    orch = await SettlementOrchestrator.load(run_id, fx=fx, store=store)   # 다른 프로세스에서 이어 가기

INTAKE → JUDGE → VERIFY → (REJUDGE) → REVIEW_HITL → (MAIL_HITL) → REPORT → COMPLETE

M5 변경(2026-12-13 결정): 모든 건이 담당자를 거친다.
- 정정요청·담당자확인: 판정 초안과 보완 메일 초안 → 담당자 승인 후 발송함 → 보완 대기. 재제출은 previous_run_id 로 새 실행.
- 승인 초안: 최종 환급 보고 → 담당자 확정 → 완료 안내 메일(입금 예정 금액) 발송함 → 정산 완료.
- 담당자가 초안을 고치면(edit·reject·판정 변경) 메일을 다시 써서 MAIL_HITL 에서 한 번 더 승인받는다.

강의의 OrchestratorAgent 는 LLM이 다음 하위 에이전트를 고른다. 정산 절차는 순서가 정해져 있어서
여기서는 BaseAgent 의 루프(run, _should_stop, max_iterations=20, hitl_interrupts)는 그대로 쓰고
단계 전환은 코드가 한다(LLM 호출 비용과 단계 누락 위험을 없앤다). LLM은 하위 에이전트 안에서만 쓴다.
상태는 단계마다 SQLite runs.state_json 에 저장한다(강의 InMemorySaver 의 영속 버전).
"""

from __future__ import annotations

import uuid
from typing import Any

from typing_extensions import Self

from pathfinder.agents.intake.agent import IntakeAgent
from pathfinder.agents.intake.checks import detect_intake_issues
from pathfinder.agents.intake.state import IntakeState
from pathfinder.agents.reporter.templates import mail_for, staff_final_report, staff_summary
from pathfinder.agents.verifier.evaluator import ClaimVerifier
from pathfinder.agents.verifier.loop import judge_with_verification
from pathfinder.core.base_agent import BaseAgent
from pathfinder.core.hitl import HITLData
from pathfinder.domain.decision import escalation_decision
from pathfinder.domain.models import Claim
from pathfinder.llm.observability import observe
from pathfinder.memory.case_memory import CaseMemory
from pathfinder.memory.store import Store
from pathfinder.orchestrator.resubmit import resubmission_diff
from pathfinder.orchestrator.review import MailResponse, StaffResponse, apply_staff_response, review_payload
from pathfinder.orchestrator.state import OrchestratorState, Phase
from pathfinder.tools.dup_sql import index_claim, prior_claims_for_receipts
from pathfinder.tools.fx import FxTable
from pathfinder.tools.inspect_lines import compute_line_calcs

STAFF_REVIEW = "staff_review"
MAIL_APPROVAL = "mail_approval"


class SettlementOrchestrator(BaseAgent[OrchestratorState]):
    store: Store
    verifier: ClaimVerifier
    judge_fn: Any
    _intake_agent: IntakeAgent | None

    @classmethod
    async def setup(  # type: ignore[override]
        cls,
        claim: Claim | None = None,
        fx: FxTable | None = None,
        store: Store | None = None,
        state: OrchestratorState | None = None,
        verifier: ClaimVerifier | None = None,
        student_key: str | None = None,
        report_total: int | None = None,
        max_iterations: int = 20,
        judge_fn: Any = None,
        previous_run_id: str | None = None,
    ) -> Self:
        self = await super().setup()
        self.store = store or Store()
        self.verifier = verifier or ClaimVerifier()
        self.judge_fn = judge_fn or judge_with_verification
        self.tools = []
        self.max_iterations = max_iterations
        self._intake_agent = None
        if state is None:
            assert claim is not None and fx is not None, "새 실행에는 claim 과 fx 가 필요합니다."
            state = OrchestratorState(
                run_id=f"{claim.claim_id}-{uuid.uuid4().hex[:8]}", claim=claim,
                calcs=compute_line_calcs(claim, fx), student_key=student_key, report_total=report_total,
                previous_run_id=previous_run_id,
            )
            self.store.save_claim(claim.claim_id, claim.model_dump(mode="json"))
        self.state = state
        self._initialized = True
        self._save()
        return self

    @classmethod
    async def load(cls, run_id: str, store: Store, verifier: ClaimVerifier | None = None, **kw: Any) -> Self:
        state = OrchestratorState.model_validate(store.load_run(run_id))
        return await cls.setup(state=state, store=store, verifier=verifier, **kw)

    # ── 루프 ──────────────────────────────────────────────
    def _should_stop(self) -> bool:
        if self.state.phase == Phase.COMPLETE:
            return True
        return super()._should_stop()

    async def _execute_single_step(self) -> None:
        handler = {
            Phase.INTAKE: self._intake,
            Phase.JUDGE: self._judge,
            Phase.REVIEW_HITL: self._review,
            Phase.MAIL_HITL: self._mail_hitl,
            Phase.REPORT: self._report,
        }[self.state.phase]
        await handler()
        await self._hook_post_step()

    async def _hook_post_step(self) -> None:
        self._save()

    def _save(self) -> None:
        self.store.save_run(
            self.state.run_id, self.state.model_dump(mode="json"), model_judge=self.state.model,
            model_verifier=self.verifier.model, threshold=self.verifier.threshold,
        )

    def _goto(self, phase: Phase) -> None:
        self.state.phase = phase
        self.state.phase_log.append(phase.value)

    # ── INTAKE ────────────────────────────────────────────
    async def _intake(self) -> None:
        s = self.state
        if not s.phase_log:
            s.phase_log.append(Phase.INTAKE.value)
            index_claim(self.store, s.claim, s.student_key)
            s.prior_receipts = prior_claims_for_receipts(self.store, s.claim, s.student_key)
        if s.intake is None:
            issues = detect_intake_issues(s.claim, s.report_total)
            if not issues:
                self._goto(Phase.JUDGE)
                return
            s.intake = IntakeState(claim_id=s.claim.claim_id, issues=issues, model=s.model)
        agent = await self._intake_agent_for()
        await agent.run()
        self._add_usage(s.intake.usage)
        s.intake.usage = {k: (0 if k != "models" else {}) for k in s.intake.usage}
        if s.intake.hitl_interrupts:
            s.hitl_interrupts = list(s.intake.hitl_interrupts)  # 학생 답을 기다린다
            return
        s.intake_notes = s.intake.notes
        self._goto(Phase.JUDGE)

    async def _intake_agent_for(self) -> IntakeAgent:
        if self._intake_agent is None or self._intake_agent.state is not self.state.intake:
            self._intake_agent = await IntakeAgent.setup(state=self.state.intake)
        return self._intake_agent

    # ── JUDGE → VERIFY → (REJUDGE) ────────────────────────
    async def _judge(self) -> None:
        s = self.state
        memory = CaseMemory(self.store)
        cases: list[dict] = []
        for line in s.claim.lines:
            for c in memory.search(line.detail, s.calcs[line.line_no].category_hint or line.item):
                if c not in cases:
                    cases.append(c)
        r = await self.judge_fn(s.claim, s.calcs, self.verifier, model=s.model, cases=cases[:6],
                                intake_notes=s.intake_notes)
        self._add_usage(r.state.usage)
        for v in r.verifications:
            self._add_usage(v.usage)
        s.verifications = [
            {"score": v.score, "code_score": v.code_score, "rubric_norm": v.rubric_norm,
             "hard_fail": v.hard_fail, "passed": v.passed, "feedback": v.feedback,
             "category_flags": [i.text() for i in v.category_flags]}
            for v in r.verifications
        ]
        for i in range(len(r.verifications)):
            s.phase_log.append(Phase.VERIFY.value if i == 0 else Phase.REJUDGE.value)
        s.first_decision, s.escalated, s.error = r.first_decision, r.escalated, r.error
        s.judge_tool_trace, s.cases_offered = list(r.state.tool_trace), len(cases[:6])
        if r.decision is None:  # 판정 실패: 담당자에게 넘긴다
            s.draft = escalation_decision(s.claim, s.calcs, r.error or "판정 없음")
            s.escalated = True
        else:
            s.draft = r.decision
        if s.first_decision is not None and s.first_decision is not s.draft:
            self.store.save_decision(s.claim.claim_id, s.run_id, 1, s.first_decision.model_dump(mode="json"),
                                     s.verifications[0] if s.verifications else None, s.first_decision.verdict)
        s.draft_decision_id = self.store.save_decision(
            s.claim.claim_id, s.run_id, max(1, len(s.verifications)), s.draft.model_dump(mode="json"),
            s.verifications[-1] if s.verifications else None, s.draft.verdict,
        )
        if s.previous_run_id:
            prev = OrchestratorState.model_validate(self.store.load_run(s.previous_run_id))
            if prev.final is not None:
                s.resubmission = resubmission_diff(prev.claim, prev.final, s.claim, s.draft)
        self._goto(Phase.REVIEW_HITL)  # 승인 초안도 담당자가 최종 환급액을 확정한다

    # ── REVIEW_HITL ───────────────────────────────────────
    async def _review(self) -> None:
        s = self.state
        if s.staff_response is None:
            mail = None if s.draft.verdict == "담당자확인" else mail_for(s.claim, s.draft, s.resubmission, s.calcs)
            report = (staff_final_report(s.claim, s.calcs, s.draft) if s.draft.verdict == "승인"
                      else staff_summary(s.claim, s.draft, s.verifications))
            payload = review_payload(
                s.claim, s.calcs, s.draft, s.verifications, s.escalated,
                mail.model_dump() if mail else None, report, s.prior_receipts, s.resubmission,
            )
            s.hitl_interrupts = [HITLData(mode="tool_result", tool_name=STAFF_REVIEW,
                                          tool_call_id=f"{s.run_id}-review", payload=payload)]
            return
        resp = StaffResponse.model_validate(s.staff_response)
        s.final = apply_staff_response(s.claim, s.calcs, s.draft, resp)
        overrides = [o.model_dump(exclude_none=True) for o in resp.line_overrides]
        agreed = resp.action == "approve" and not overrides and (not resp.verdict or resp.verdict == s.draft.verdict)
        self.store.save_staff_review(s.claim.claim_id, s.draft_decision_id, resp.action, s.final.verdict,
                                     agreed, resp.comment, overrides)
        self._remember(resp)
        unchanged = (resp.action == "approve" and not overrides and s.draft.verdict != "담당자확인"
                     and (not resp.verdict or resp.verdict == s.draft.verdict))
        s.mail = mail_for(s.claim, s.final, s.resubmission, s.calcs)
        if unchanged:  # 담당자가 본 메일 초안을 그대로(또는 본문만 고쳐) 승인
            if resp.mail_body:
                s.mail.body = resp.mail_body
            s.mail_approved = True
            self._goto(Phase.REPORT)
        else:          # 판정이 바뀌었으니 새 메일을 한 번 더 승인받는다
            self._goto(Phase.MAIL_HITL)

    # ── MAIL_HITL ─────────────────────────────────────────
    async def _mail_hitl(self) -> None:
        s = self.state
        if s.mail_response is None:
            s.hitl_interrupts = [HITLData(
                mode="tool_result", tool_name=MAIL_APPROVAL, tool_call_id=f"{s.run_id}-mail",
                payload={"claim_id": s.claim.claim_id, "reason": "담당자 결정을 반영해 다시 쓴 학생 메일입니다. 발송을 승인해 주십시오.",
                         "final_verdict": s.final.verdict, "final_total": s.final.total, "mail_draft": s.mail.model_dump(),
                         "expected_response": {"action": "send|edit|cancel", "body": "(edit 일 때) 고친 본문"}},
            )]
            return
        r = MailResponse.model_validate(s.mail_response)
        if r.action == "cancel":
            s.mail, s.mail_approved = None, False
        else:
            if r.action == "edit":
                s.mail.body = r.body
            s.mail_approved = True
        self._goto(Phase.REPORT)

    def _remember(self, resp: StaffResponse) -> None:
        """담당자 결정을 사례 메모리에 남긴다: 고친 항목, 그리고 담당자확인(D6)이던 항목."""
        s = self.state
        memory = CaseMemory(self.store)
        by_line = {l.line_no: l for l in s.claim.lines}
        draft_j = {j.line_no: j for j in s.draft.lines}
        final_j = {j.line_no: j for j in s.final.lines}
        touched = {o.line_no for o in resp.line_overrides} | {n for n, j in draft_j.items() if j.defect_code == "D6"}
        for n in sorted(touched):
            line, d, f = by_line[n], draft_j[n], final_j[n]
            note = f", 비고 {line.note}" if line.note else ""
            memory.put(
                item=f.category, defect_code=f.defect_code,
                summary=f"{line.detail} (칸 {line.item}{note})",
                decision=(f"에이전트 {d.category}/{d.defect_code or '결함 없음'} → 담당자 {f.category}/"
                          f"{f.defect_code or '결함 없음'}, 신청건 {s.final.verdict}. {resp.comment}").strip(),
            )
        if resp.action == "reject":
            memory.put(item="신청건", defect_code="", summary=f"{s.claim.claim_id} 초안 반려",
                       decision=f"담당자 직접 판정 {resp.verdict}. {resp.comment}")

    # ── REPORT ────────────────────────────────────────────
    async def _report(self) -> None:
        s = self.state
        final = s.final or s.draft
        s.final = final
        s.report = {
            "staff_report": (staff_final_report(s.claim, s.calcs, final) if final.verdict == "승인"
                             else staff_summary(s.claim, final, s.verifications)),
        }
        if s.mail is not None and s.mail_approved:
            m = s.mail
            s.outbox_id = self.store.save_mail(s.claim.claim_id, s.run_id, m.kind, m.to_name, m.subject, m.body,
                                               (s.staff_response or {}).get("comment", ""))
            s.report["student_mail"] = m.body
        s.status = "정산 완료(입금 예정)" if final.verdict == "승인" else "보완 대기"
        self._goto(Phase.COMPLETE)

    # ── HITL 재개 ─────────────────────────────────────────
    @observe(name="orchestrator_resume", capture_input=False, capture_output=False)
    async def resume(self, response: dict[str, Any]) -> None:
        """학생 답({"answers": [...]}), 담당자 응답(StaffResponse), 메일 승인(MailResponse)으로 재개하고 다시 run 한다."""
        s = self.state
        if not s.hitl_interrupts:
            raise RuntimeError("재개할 HITL 중단이 없습니다.")
        h = s.hitl_interrupts[0]
        if h.tool_name == STAFF_REVIEW:
            StaffResponse.model_validate(response)  # 형식 오류는 여기서 바로 알린다
            s.staff_response = response
            h.payload = {**h.payload, "staff_response": response}
            s.hitl_interrupts = []
        elif h.tool_name == MAIL_APPROVAL:
            MailResponse.model_validate(response)
            s.mail_response = response
            s.hitl_interrupts = []
        else:  # 접수 단계 ask_user
            agent = await self._intake_agent_for()
            ih = agent.state.hitl_interrupts[0]
            ih.payload["answers"] = response["answers"]
            if response.get("rejected"):
                ih.rejected = True
            await agent._resume_hitl()
            for q, a in zip(ih.payload.get("questions", []), response["answers"]):
                self.store.save_student_answer(s.claim.claim_id, s.run_id, q["question"], a)
            s.hitl_interrupts = []
        self.state.iteration_count = 0
        self._save()
        await self.run()

    def _add_usage(self, u: dict) -> None:
        for k in ("llm_calls", "prompt_tokens", "completion_tokens", "cost_usd"):
            self.state.usage[k] = self.state.usage.get(k, 0) + (u.get(k, 0) or 0)
        for m, n in (u.get("models") or {}).items():
            self.state.usage.setdefault("models", {})
            self.state.usage["models"][m] = self.state.usage["models"].get(m, 0) + n
