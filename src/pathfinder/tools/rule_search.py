"""lec04_02 search.py 패턴: 조항 검색 도구 (search_rules)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pathfinder.core.tool import BaseTool, ToolResult
from pathfinder.domain.rules import load_rules
from pathfinder.tools.schemas import SEARCH_RULES_PARAMS

if TYPE_CHECKING:
    from pathfinder.agents.judge.state import JudgeState


class SearchRulesTool(BaseTool["JudgeState"]):
    name = "search_rules"
    description = "Pathfinder 정산 조항(PF-R1~R6)을 단어나 조항 ID로 찾아 원문을 반환한다. 근거 조항을 확인할 때 쓴다."
    parameters = SEARCH_RULES_PARAMS

    async def _execute(self, state: "JudgeState", **kwargs: Any) -> ToolResult:
        state.tool_trace.append(self.name)
        hits = load_rules().search(kwargs.get("query", ""))
        if not hits:
            hits = list(load_rules().clauses.items())
        return ToolResult(content="\n".join(f"{cid}: {text}" for cid, text in hits), artifact=hits)
