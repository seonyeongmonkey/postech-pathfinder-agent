"""lec05 구성(tools.py): 접수 에이전트 도구. ask_user(lec07_02) + finish_intake."""

from __future__ import annotations

from typing import Any

from pathfinder.agents.intake.state import IntakeState
from pathfinder.core.tool import BaseTool, ToolResult
from pathfinder.tools.ask_user import AskUserQuestionTool
from pathfinder.tools.schemas import obj


class AskStudentTool(AskUserQuestionTool):
    """ask_user 답을 접수 상태에도 남긴다."""

    async def _post_execute_hook(self, state: IntakeState, result: ToolResult) -> None:  # type: ignore[override]
        if result.hitl_data is None and isinstance(result.artifact, list):
            questions = [q.strip() for q in result.content.split("\n\n")]
            for block, answer in zip(questions, result.artifact):
                state.answers.append({"question": block.split("\n")[0], "answer": answer})


class FinishIntakeTool(BaseTool[IntakeState]):
    name = "finish_intake"
    description = "학생 답을 받은 뒤 접수를 마치고, 판정 담당에게 넘길 메모를 남긴다."
    parameters = obj({"notes": {"type": "string", "description": "질문별 학생 답과 담당자가 알아야 할 점"}})

    async def _execute(self, state: IntakeState, **kwargs: Any) -> ToolResult:
        if not state.answers:
            return ToolResult(content="아직 학생 답이 없습니다. 먼저 ask_user 로 질문하세요.")
        state.notes = kwargs.get("notes", "")
        state.finished = True
        return ToolResult(content="접수 완료")


def intake_tools() -> list[BaseTool]:
    return [AskStudentTool(), FinishIntakeTool()]
