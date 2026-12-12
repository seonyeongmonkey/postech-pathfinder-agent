"""BaseAgent 루프·도구·HITL 을 가짜 LLM으로 시험한다 (API 호출 없음)."""

import asyncio
import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from pathfinder.agents.judge.agent import JudgeAgent
from pathfinder.agents.judge.state import JudgeState
from pathfinder.core import base_agent
from pathfinder.core.base_agent import BaseAgent, MaxIterationError
from pathfinder.core.state import BaseAgentState
from pathfinder.domain.models import Claim, LineItem
from pathfinder.tools.ask_user import AskUserQuestionTool
from pathfinder.tools.fx import FxTable
from pathfinder.tools.inspect_lines import compute_line_calcs


def _call(name, args, i=0):
    return SimpleNamespace(id=f"c{i}", function=SimpleNamespace(name=name, arguments=json.dumps(args, ensure_ascii=False)))


class FakeRouter:
    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    async def acompletion(self, **kwargs):
        self.calls += 1
        tool_calls = self.script.pop(0) if self.script else []
        msg = SimpleNamespace(content="", tool_calls=tool_calls)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None, _hidden_params={})


@pytest.fixture
def claim():
    lines = [
        LineItem(claim_id="T", line_no=1, receipt_no="R1", item="참가비", detail="학회 등록비", pay_date=date(2026, 11, 2),
                 currency="KRW", amount_foreign=Decimal(100000), claimed_krw=100000, has_evidence=True),
        LineItem(claim_id="T", line_no=2, receipt_no="R2", item="기타", detail="학회 기간 식비", pay_date=date(2026, 11, 2),
                 currency="KRW", amount_foreign=Decimal(30000), claimed_krw=30000, has_evidence=True),
    ]
    return Claim(claim_id="T", domestic=True, country="대한민국", city="제주", event_start=date(2026, 11, 22),
                 event_end=date(2026, 11, 25), depart=date(2026, 11, 21), return_=date(2026, 11, 26),
                 schedule_changed=False, reason_doc=None, lines=lines)


def _submit(lines, i=1):
    return [_call("submit_decision", {"lines": lines, "summary": "요약"}, i)]


GOOD = [
    {"line_no": 1, "category": "참가비", "defect_code": "", "clause_ids": [], "message": "", "rationale": "등록비"},
    {"line_no": 2, "category": "식비", "defect_code": "D1", "clause_ids": ["PF-R1"],
     "message": "식비는 정산되지 않습니다.", "rationale": "식비"},
]


def _run(claim, script, monkeypatch, max_iterations=6):
    fake = FakeRouter(script)
    monkeypatch.setattr(base_agent, "get_router", lambda: fake)
    state = JudgeState(claim=claim, calcs=compute_line_calcs(claim, FxTable({})), model="fake")

    async def go():
        agent = await JudgeAgent.setup(state=state, max_iterations=max_iterations)
        await agent.run()

    asyncio.run(go())
    return state, fake


def test_judge_inspect_then_submit_amounts_from_code(claim, monkeypatch):
    state, fake = _run(claim, [[_call("inspect_lines", {"claim_id": "T"})], _submit(GOOD)], monkeypatch)
    assert fake.calls == 2 and state.tool_trace == ["inspect_lines", "submit_decision"]
    d = state.decision
    assert d.verdict == "정정요청" and d.allowed_krw == {1: 100000, 2: 0} and d.total == 100000


def test_submit_validation_error_then_retry(claim, monkeypatch):
    missing = _submit(GOOD[:1], 1)
    no_clause = _submit([GOOD[0], {**GOOD[1], "clause_ids": []}], 2)
    state, fake = _run(claim, [missing, no_clause, _submit(GOOD, 3)], monkeypatch)
    assert fake.calls == 3 and state.decision is not None
    tool_msgs = [m["content"] for m in state.messages if m["role"] == "tool"]
    assert "빠진 항목 번호: [2]" in tool_msgs[0]
    assert "근거 조항" in tool_msgs[1]


def test_no_tool_call_gets_error_and_max_iterations(claim, monkeypatch):
    with pytest.raises(MaxIterationError):
        _run(claim, [[], [], []], monkeypatch, max_iterations=3)


class AskAgent(BaseAgent[BaseAgentState]):
    @classmethod
    async def setup(cls, state):  # type: ignore[override]
        self = await super().setup()
        self.state, self.tools, self.max_iterations = state, [AskUserQuestionTool()], 3
        self._initialized = True
        return self


def test_ask_user_interrupts_and_resumes(monkeypatch):
    q = {"questions": [{"question": "숙박 영수증이 보이지 않습니다. 어떻게 하시겠습니까?", "header": "숙박 영수증",
                        "multiSelect": False,
                        "options": [{"label": "첨부하겠습니다", "description": "영수증 추가"},
                                    {"label": "숙박하지 않았습니다", "description": "숙박비 삭제"}]}]}
    fake = FakeRouter([[_call("ask_user", q)]])
    monkeypatch.setattr(base_agent, "get_router", lambda: fake)
    state = BaseAgentState(model="fake", messages=[{"role": "user", "content": "접수"}])

    async def go():
        agent = await AskAgent.setup(state)
        await agent.run()
        assert len(state.hitl_interrupts) == 1 and state.hitl_interrupts[0].tool_call_id == "c0"
        state.hitl_interrupts[0].payload["answers"] = ["숙박하지 않았습니다"]
        await agent._resume_hitl()

    asyncio.run(go())
    assert state.hitl_interrupts == []
    last = state.messages[-1]
    assert last["role"] == "tool" and last["tool_call_id"] == "c0" and "숙박하지 않았습니다" in last["content"]
