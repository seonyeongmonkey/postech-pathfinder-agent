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


def test_auto_approve_no_hitl(ts, tmp_path):
    store = Store(tmp_path / "t.db")

    async def go():
        o = await _orch(ts, "PF-015", store)
        await o.run()
        return o

    o = asyncio.run(go())
    assert o.state.phase == Phase.COMPLETE
    assert o.state.final.verdict == "승인"
    assert not o.state.hitl_interrupts
    assert store.staff_reviews("PF-015") == []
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

    async def second():  # 다른 프로세스에서 이어 가는 것처럼 DB 에서 다시 읽는다
        o2 = await SettlementOrchestrator.load(o.state.run_id, store=store,
                                               verifier=ClaimVerifier(use_llm=False), judge_fn=fake_judge)
        await o2.resume({"action": "approve", "verdict": "승인", "comment": "본인 부담분만 신청"})
        return o2

    o2 = asyncio.run(second())
    assert o2.state.phase == Phase.COMPLETE
    assert o2.state.final.verdict == "승인"
    assert all(j.defect_code != "D6" for j in o2.state.final.lines)
    reviews = store.staff_reviews("PF-085")
    assert len(reviews) == 1 and reviews[0]["staff_verdict"] == "승인"
    assert any(c["defect_code"] == "" for c in CaseMemory(store).all())  # D6 항목이 사례로 남는다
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
