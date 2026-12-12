"""P4 Ch02 InMemoryStore 검색 패턴: 과거 담당자 결정 사례 검색 (search_cases).

M2 에서는 state.cases(메모리 목록)를 검색한다. M4 에서 memory/case_memory.py(SQLite, 네임스페이스
("staff_decisions", 항목))로 바꾼다. 사례 dict 키: item, defect_code, summary, decision.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pathfinder.core.tool import BaseTool, ToolResult
from pathfinder.tools.schemas import SEARCH_CASES_PARAMS

if TYPE_CHECKING:
    from pathfinder.agents.judge.state import JudgeState

TOP_K = 3


def rank_cases(cases: list[dict[str, Any]], query: str, item: str, defect: str) -> list[dict[str, Any]]:
    words = [w for w in query.split() if w]

    def score(c: dict[str, Any]) -> int:
        s = 3 * (bool(item) and c.get("item") == item) + 2 * (bool(defect) and c.get("defect_code") == defect)
        return s + sum(w in c.get("summary", "") for w in words)

    ranked = sorted(cases, key=score, reverse=True)
    return [c for c in ranked if score(c) > 0][:TOP_K]


class SearchCasesTool(BaseTool["JudgeState"]):
    name = "search_cases"
    description = (
        "비슷한 내역에 대한 과거 담당자 결정 사례를 최대 3개 찾는다. 분류나 결함 판단이 애매할 때 참고한다. "
        "사례는 참고일 뿐이고 조항이 우선이다."
    )
    parameters = SEARCH_CASES_PARAMS

    async def _execute(self, state: "JudgeState", **kwargs: Any) -> ToolResult:
        state.tool_trace.append(self.name)
        hits = rank_cases(state.cases, kwargs.get("query", ""), kwargs.get("item", ""), kwargs.get("defect", ""))
        if not hits:
            return ToolResult(content="비슷한 과거 담당자 결정 사례가 없습니다.", artifact=[])
        lines = [
            f"- [{c.get('item')}/{c.get('defect_code') or '결함 없음'}] {c.get('summary')} → 담당자 결정: {c.get('decision')}"
            for c in hits
        ]
        return ToolResult(content="\n".join(lines), artifact=hits)
