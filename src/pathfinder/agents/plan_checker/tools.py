"""lec05 구성(tools.py) + lec04_02 도구 패턴: inspect_plan, lookup_conference, record_conference, submit_plan_review.

학회 조회: 가상 학회 목록(합성 데이터용)을 먼저 보고, 없으면 웹 검색 결과를 돌려준다.
웹 결과에서 학회 기간·개최지를 읽어 내는 것은 LLM(record_conference)이고, 계획서와 날짜를 비교하는 것은 코드다.
LLM이 지어내지 못하게, 근거로 든 검색 결과 번호와 그 결과에 실제로 있는 문구(quote)를 함께 내야 한다.
"""

from __future__ import annotations

from typing import Any

from pathfinder.agents.plan_checker.schemas import PlanReview
from pathfinder.agents.plan_checker.state import PlanReviewState
from pathfinder.core.tool import BaseTool, ToolResult
from datetime import date

from pathfinder.domain.models import ConferenceMatch
from pathfinder.tools.plan_checks import ConferenceRegistry, render_plan
from pathfinder.tools.schemas import obj
from pathfinder.tools.web_search import search_web


class InspectPlanTool(BaseTool[PlanReviewState]):
    name = "inspect_plan"
    description = "계획서 내용과 코드 계산 결과(학회 조회, 일정 일수, 소요예산 분류·합계·한도)를 돌려준다."
    parameters = obj({"plan_id": {"type": "string"}})

    async def _execute(self, state: PlanReviewState, **kwargs: Any) -> ToolResult:
        state.tool_trace.append(self.name)
        return ToolResult(content=render_plan(state.plan, state.calc), artifact=state.calc)


class LookupConferenceTool(BaseTool[PlanReviewState]):
    name = "lookup_conference"
    description = ("학회 이름으로 학회 정보를 찾는다. 학회 목록에 없으면 웹 검색 결과(W1, W2, ...)를 돌려준다. "
                   "웹 결과를 받으면 record_conference 로 기간·개최지를 기록한다.")
    parameters = obj({"name": {"type": "string", "description": "학회 이름 (검색어로는 학회 이름만 쓴다)"}})

    def __init__(self, registry: ConferenceRegistry | None = None, web: Any = None) -> None:
        self.registry = registry or ConferenceRegistry()
        self.web = web or search_web

    async def _execute(self, state: PlanReviewState, **kwargs: Any) -> ToolResult:
        state.tool_trace.append(self.name)
        name = kwargs.get("name", "")
        c = self.registry.lookup(name)
        if c is None:
            rows = self.web(f"{name} conference dates location")
            if not rows:
                return ToolResult(content="학회 목록과 웹 검색 모두에서 찾지 못했습니다.")
            start = len(state.web_results)
            lines = ["학회 목록에는 없습니다. 웹 검색 결과:"]
            for i, r in enumerate(rows, start + 1):
                wid = f"W{i}"
                state.web_results[wid] = r
                lines.append(f"[{wid}] {r['title'][:120]}\n    {r['snippet']}")
            lines.append("이 결과에서 학회 기간·개최지를 읽을 수 있으면 record_conference 로 기록하세요. "
                         "결과끼리 내용이 다르면 found=false 로 기록하고 notes 에 적으세요.")
            return ToolResult(content="\n".join(lines), artifact=rows)
        return ToolResult(
            content=f"{c['name']} | 분야 {c.get('field')} | {c.get('country')} {c.get('city')} | "
                    f"{c['start']} ~ {c['end']} | 출처 {c.get('source')}",
            artifact=c,
        )


class RecordConferenceTool(BaseTool[PlanReviewState]):
    name = "record_conference"
    description = ("웹 검색 결과에서 읽은 학회 정보를 기록한다. 근거 결과 번호(evidence_id)와 그 결과에 실제로 있는 문구(quote)를 "
                   "그대로 적는다. 계획서 날짜와의 비교는 시스템이 한다.")
    parameters = obj({
        "found": {"type": "boolean", "description": "검색 결과로 이 학회의 기간·개최지를 확인할 수 있으면 true"},
        "name": {"type": "string"},
        "start": {"type": "string", "description": "YYYY-MM-DD, 모르면 빈 문자열"},
        "end": {"type": "string", "description": "YYYY-MM-DD, 모르면 빈 문자열"},
        "city": {"type": "string", "description": "검색 결과에 나온 개최 도시"},
        "city_same_as_plan": {"type": "boolean", "description": "계획서의 도시와 같은 도시인지 (표기만 다른 경우 true)"},
        "field": {"type": "string", "description": "학회 분야 (검색 결과로 알 수 있는 만큼)"},
        "evidence_id": {"type": "string", "description": "근거로 삼은 검색 결과 번호, 예: W2"},
        "quote": {"type": "string", "description": "그 결과의 제목이나 요약에 그대로 있는 문구 (기간·개최지가 담긴 부분)"},
        "notes": {"type": "string"},
    })

    async def _execute(self, state: PlanReviewState, **kwargs: Any) -> ToolResult:
        kwargs.pop("tool_call_id", None)
        state.tool_trace.append(self.name)
        if not kwargs.get("found"):
            state.calc.conference = ConferenceMatch(found=False, source=f"웹 검색: 확인 불가. {kwargs.get('notes', '')}".strip())
            return ToolResult(content="기록했습니다: 확인 불가")
        r = state.web_results.get(kwargs.get("evidence_id", ""))
        quote = (kwargs.get("quote") or "").strip()
        if r is None:
            return ToolResult(content=f"없는 검색 결과 번호입니다: {kwargs.get('evidence_id')}. 있는 번호: {list(state.web_results)}")
        norm = lambda t: " ".join(t.split())  # noqa: E731
        if not quote or norm(quote) not in norm(r["title"] + " " + r["snippet"]):
            return ToolResult(content="quote 가 그 검색 결과에 그대로 있지 않습니다. 결과에 있는 문구를 그대로 옮겨 주세요.")
        try:
            start, end = date.fromisoformat(kwargs["start"]), date.fromisoformat(kwargs["end"])
        except Exception:  # noqa: BLE001
            return ToolResult(content="start·end 를 YYYY-MM-DD 로 적어 주세요. 모르면 found=false 로 기록하세요.")
        plan = state.plan
        state.calc.conference = ConferenceMatch(
            found=True, name=kwargs.get("name"), field=kwargs.get("field") or None, city=kwargs.get("city"),
            country=None, start=start, end=end,
            source=f"웹 검색 [{kwargs['evidence_id']}] \"{quote[:160]}\" (LLM이 읽은 값, 원문 확인 권장)",
            dates_match=(start == plan.event_start and end == plan.event_end),
            city_match=bool(kwargs.get("city_same_as_plan")),
        )
        m = state.calc.conference
        return ToolResult(content=f"기록했습니다. 계획서와 날짜 {'일치' if m.dates_match else '불일치'}, "
                                  f"개최지 {'일치' if m.city_match else '불일치'} (시스템 비교).")


class SubmitPlanReviewTool(BaseTool[PlanReviewState]):
    name = "submit_plan_review"
    description = "담당자용 요약, 전공 관련성 의견, 미지원 예산 줄의 학생 안내 문구를 제출한다. 숫자는 새로 만들지 않는다."
    parameters = obj({
        "summary": {"type": "string"},
        "major_fit": {"type": "string", "enum": ["관련 높음", "관련 있음", "확인 필요"]},
        "major_fit_reason": {"type": "string"},
        "row_messages": {
            "type": "array",
            "items": obj({"row_no": {"type": "integer"}, "message": {"type": "string"}}),
            "description": "미지원 예산 줄마다 하나. 미지원 줄이 없으면 빈 목록 []",
        },
    })

    async def _execute(self, state: PlanReviewState, **kwargs: Any) -> ToolResult:
        kwargs.pop("tool_call_id", None)
        state.tool_trace.append(self.name)
        need = {r.row_no for r in state.calc.unsupported_rows}
        # 지원 줄에 쓴 문구는 버린다(strict 스키마라 빈 목록 대신 채워 오는 경우가 있음)
        rows = {int(r["row_no"]): r["message"].strip() for r in kwargs.pop("row_messages", [])
                if int(r["row_no"]) in need and r["message"].strip()}
        errors = []
        if missing := sorted(need - set(rows)):
            errors.append(f"미지원 줄의 안내 문구가 없습니다: {missing}")
        if errors:
            return ToolResult(content="제출 오류, 고쳐서 다시 제출하세요:\n" + "\n".join(errors))
        try:
            state.review = PlanReview(row_messages=rows, **kwargs)
        except Exception as e:  # noqa: BLE001
            return ToolResult(content=f"제출 형식 오류: {e}")
        return ToolResult(content="제출 완료", artifact=state.review)


def plan_tools() -> list[BaseTool]:
    return [InspectPlanTool(), LookupConferenceTool(), RecordConferenceTool(), SubmitPlanReviewTool()]
