"""M4: SQLite store, 사례 메모리, 담당자 응답 적용, 오케스트레이터 HITL 중단·재개 (LLM 없이 rules 판정으로)."""

import asyncio

import pytest

from pathfinder.agents.judge.state import JudgeState
from pathfinder.agents.verifier.evaluator import ClaimVerifier
from pathfinder.agents.verifier.loop import LoopResult
from pathfinder.domain.decision import rules_decide
from pathfinder.memory.case_memory import CaseMemory
from pathfinder.memory.store import Store
from pathfinder.orchestrator.agent import STAFF_REVIEW, SettlementOrchestrator
from pathfinder.orchestrator.review import StaffResponse, apply_staff_response
from pathfinder.orchestrator.state import Phase
from pathfinder.settings import TESTSET_100
from pathfinder.tools.inspect_lines import compute_line_calcs

pytestmark = pytest.mark.skipif(not TESTSET_100.exists(), reason="테스트셋 xlsx 없음")


@pytest.fixture(scope="module")
def ts():
    from pathfinder.parsers.testset import load_testset
    return load_testset()


def _claim(ts, cid):
    return next(c for c in ts.claims if c.claim_id == cid)


async def fake_judge(claim, calcs, verifier, model=None, cases=None, intake_notes=None):
    """판정 에이전트 대신 rules 판정을 돌려준다."""
    d = rules_decide(claim, calcs)
    st = JudgeState(claim=claim, calcs=calcs)
    st.tool_trace = ["inspect_lines", "submit_decision"]
    return LoopResult(decision=d, state=st, verifications=[], first_decision=d)


async def _orch(ts, cid, store):
    return await SettlementOrchestrator.setup(
        claim=_claim(ts, cid), fx=ts.fx, store=store,
        verifier=ClaimVerifier(use_llm=False), judge_fn=fake_judge,
    )


def test_store_and_case_memory(tmp_path):
    store = Store(tmp_path / "t.db")
    mem = CaseMemory(store)
    mem.put(item="숙박비", defect_code="D6", summary="호텔 2인 1실 (비고 2인 1실)", decision="절반만 인정")
    mem.put(item="식비", defect_code="D1", summary="학회 기간 식비", decision="미지원 안내")
    hits = mem.search("2인 1실 호텔", item="숙박비")
    assert hits and hits[0]["item"] == "숙박비"
    with pytest.raises(Exception):
        store.query("DELETE FROM case_memory")  # SQL 도구는 조회만
    store.close()


def test_approve_goes_through_final_report(ts, tmp_path):
    """승인 초안도 최종 환급 보고로 담당자 확정을 받고, 완료 메일이 발송함에 들어간다."""
    store = Store(tmp_path / "t.db")

    async def go():
        o = await _orch(ts, "PF-015", store)
        await o.run()
        assert o.state.phase == Phase.REVIEW_HITL
        p = o.state.hitl_interrupts[0].payload
        assert p["draft_verdict"] == "승인" and "최종 환급액" in p["staff_report"]
        assert p["mail_draft"]["kind"] == "completion"
        await o.resume({"action": "approve", "comment": "확인"})
        return o

    o = asyncio.run(go())
    assert o.state.phase == Phase.COMPLETE and o.state.status == "정산 완료(입금 예정)"
    mail = store.outbox("PF-015")
    assert len(mail) == 1 and f"{o.state.final.total:,}원" in mail[0]["body"]
    assert store.staff_reviews("PF-015")[0]["staff_agreed"] == 1
    store.close()


def test_d6_interrupt_load_resume(ts, tmp_path):
    store = Store(tmp_path / "t.db")

    async def first():
        o = await _orch(ts, "PF-085", store)
        await o.run()
        return o

    o = asyncio.run(first())
    assert o.state.phase == Phase.REVIEW_HITL
    assert o.state.draft.verdict == "담당자확인"
    h = o.state.hitl_interrupts[0]
    assert h.tool_name == STAFF_REVIEW and h.payload["draft_verdict"] == "담당자확인"
    assert h.payload["mail_draft"] is None  # 담당자확인 건은 결정 후에 메일을 쓴다

    async def second():  # 다른 프로세스에서 이어 가는 것처럼 DB 에서 다시 읽는다
        o2 = await SettlementOrchestrator.load(o.state.run_id, store=store,
                                               verifier=ClaimVerifier(use_llm=False), judge_fn=fake_judge)
        await o2.resume({"action": "approve", "verdict": "승인", "comment": "본인 부담분만 신청"})
        assert o2.state.phase == Phase.MAIL_HITL  # 판정이 바뀌어 새로 쓴 메일을 한 번 더 승인
        assert store.outbox("PF-085") == []
        await o2.resume({"action": "send"})
        return o2

    o2 = asyncio.run(second())
    assert o2.state.phase == Phase.COMPLETE
    assert o2.state.final.verdict == "승인"
    assert all(j.defect_code != "D6" for j in o2.state.final.lines)
    assert store.outbox("PF-085")[0]["kind"] == "completion"
    reviews = store.staff_reviews("PF-085")
    assert len(reviews) == 1 and reviews[0]["staff_verdict"] == "승인"
    assert any(c["defect_code"] == "" for c in CaseMemory(store).all())  # D6 항목이 사례로 남는다
    store.close()


def test_correction_then_resubmission(ts, tmp_path):
    """정정 메일은 담당자 승인 후 발송함 → 재제출(식비 줄 삭제) → 지난번 지적 해결 표시 → 최종 확정 → 완료 메일."""
    store = Store(tmp_path / "t.db")
    claim = _claim(ts, "PF-025")

    async def go():
        o = await _orch(ts, "PF-025", store)
        await o.run()
        p = o.state.hitl_interrupts[0].payload
        assert p["draft_verdict"] == "정정요청" and p["mail_draft"]["kind"] == "correction"
        assert store.outbox("PF-025") == []                 # 승인 전에는 발송함에 없다
        await o.resume({"action": "approve"})
        assert o.state.status == "보완 대기" and len(store.outbox("PF-025")) == 1

        fixed = claim.model_copy(update={"lines": [l for l in claim.lines if l.item != "식비"]})
        o2 = await SettlementOrchestrator.setup(claim=fixed, fx=ts.fx, store=store, verifier=ClaimVerifier(use_llm=False),
                                                judge_fn=fake_judge, previous_run_id=o.state.run_id)
        await o2.run()
        p2 = o2.state.hitl_interrupts[0].payload
        assert p2["draft_verdict"] == "승인"
        assert p2["resubmission"] and all(r["status"] == "삭제됨" for r in p2["resubmission"])
        await o2.resume({"action": "approve"})
        return o2

    o2 = asyncio.run(go())
    assert o2.state.status == "정산 완료(입금 예정)"
    assert [m["kind"] for m in store.outbox("PF-025")] == ["correction", "completion"]
    store.close()


def test_plan_flow(tmp_path):
    from pathfinder.agents.plan_checker.schemas import PlanReview
    from pathfinder.agents.plan_checker.state import PlanReviewState
    from pathfinder.orchestrator.plan_flow import PlanOrchestrator, PlanPhase
    from pathfinder.parsers.plans import load_plans

    async def fake_review(plan, calc, model):
        st = PlanReviewState(plan=plan, calc=calc)
        st.review = PlanReview(summary="요약", major_fit="관련 높음", major_fit_reason="-",
                               row_messages={r.row_no: "지원 항목이 아닙니다(PF-R1)." for r in calc.unsupported_rows})
        return st

    plans = load_plans()
    store = Store(tmp_path / "t.db")

    async def go(pid, resp):
        o = await PlanOrchestrator.setup(plan=plans[pid], store=store, review_fn=fake_review)
        await o.run()
        assert o.state.phase == PlanPhase.STAFF_HITL
        payload = o.state.hitl_interrupts[0].payload
        o2 = await PlanOrchestrator.load(o.state.run_id, store=store, review_fn=fake_review)
        await o2.resume(resp)
        return payload, o2

    p, o = asyncio.run(go("PL-025", {"action": "approve"}))
    assert p["mail_draft_if_approved"]["kind"] == "plan_correction"
    assert any("지원하지 않는 예산 항목이 2건" in f for f in p["flags"])
    assert o.state.decision == "승인" and len(store.outbox("PL-025")) == 1

    p, o = asyncio.run(go("PL-201", {"action": "hold", "comment": "학회 날짜 확인 요청"}))
    assert any("다릅니다" in f for f in p["flags"])
    assert store.outbox("PL-201") == []                   # 보류·반려는 에이전트 메일 없음

    p, _ = asyncio.run(go("PL-202", {"action": "reject"}))
    assert any("확인하지 못했습니다" in f for f in p["flags"]) and any("한도" in f for f in p["flags"])
    assert len(store.plan_reviews()) == 3
    store.close()


def test_staff_edit_recomputes(ts):
    claim = _claim(ts, "PF-015")
    calcs = compute_line_calcs(claim, ts.fx)
    draft = rules_decide(claim, calcs)
    n = draft.lines[0].line_no
    resp = StaffResponse(action="edit", line_overrides=[{"line_no": n, "defect_code": "D3", "message": "영수증 첨부"}])
    final = apply_staff_response(claim, calcs, draft, resp)
    assert final.allowed_krw[n] == 0
    assert final.verdict == "정정요청"  # 금액·판정은 시스템이 다시 계산


def test_staff_response_validation():
    with pytest.raises(ValueError):
        StaffResponse(action="reject")
    with pytest.raises(ValueError):
        StaffResponse(action="approve", verdict="담당자확인")
