"""lec05 구성(tools.py) + lec04_02 도구 패턴: inspect_plan, lookup_conference, submit_plan_review."""

from __future__ import annotations

from typing import Any

from pathfinder.agents.plan_checker.schemas import PlanReview
from pathfinder.agents.plan_checker.state import PlanReviewState
from pathfinder.core.tool import BaseTool, ToolResult
from pathfinder.tools.plan_checks import ConferenceRegistry, render_plan
from pathfinder.tools.schemas import obj


class InspectPlanTool(BaseTool[PlanReviewState]):
    name = "inspect_plan"
    description = "계획서 내용과 코드 계산 결과(학회 조회, 일정 일수, 소요예산 분류·합계·한도)를 돌려준다."
    parameters = obj({"plan_id": {"type": "string"}})

    async def _execute(self, state: PlanReviewState, **kwargs: Any) -> ToolResult:
        state.tool_trace.append(self.name)
        return ToolResult(content=render_plan(state.plan, state.calc), artifact=state.calc)


class LookupConferenceTool(BaseTool[PlanReviewState]):
    name = "lookup_conference"
    description = "학회 이름으로 학회 정보(분야, 개최지, 기간, 출처)를 찾는다. 운영 시 웹 검색으로 바뀌는 도구."
    parameters = obj({"name": {"type": "string", "description": "학회 이름"}})

    def __init__(self, registry: ConferenceRegistry | None = None) -> None:
        self.registry = registry or ConferenceRegistry()

    async def _execute(self, state: PlanReviewState, **kwargs: Any) -> ToolResult:
        state.tool_trace.append(self.name)
        c = self.registry.lookup(kwargs.get("name", ""))
        if c is None:
            return ToolResult(content="찾지 못했습니다.")
        return ToolResult(
            content=f"{c['name']} | 분야 {c.get('field')} | {c.get('country')} {c.get('city')} | "
                    f"{c['start']} ~ {c['end']} | 출처 {c.get('source')}",
            artifact=c,
        )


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
    return [InspectPlanTool(), LookupConferenceTool(), SubmitPlanReviewTool()]
