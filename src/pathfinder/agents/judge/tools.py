"""lec05 구성(tools.py): 판정 에이전트에 주는 도구 묶음.

ask_user 는 접수 단계 전용이라 판정 에이전트에는 주지 않는다(IntakeAgent, M4).
"""

from __future__ import annotations

from pathfinder.core.tool import BaseTool
from pathfinder.tools.case_search import SearchCasesTool
from pathfinder.tools.inspect_lines import InspectLinesTool
from pathfinder.tools.rule_search import SearchRulesTool
from pathfinder.tools.submit_decision import SubmitDecisionTool


def judge_tools() -> list[BaseTool]:
    return [InspectLinesTool(), SearchRulesTool(), SearchCasesTool(), SubmitDecisionTool()]
