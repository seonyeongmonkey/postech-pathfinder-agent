"""lec07_02_ask_user 패턴: AskUserQuestionOption, AskUserQuestion, AskUserQuestionPayload, AskUserQuestionTool.

접수 단계 전용(IntakeAgent, M4). 답이 없으면 HITL(tool_call 모드)로 멈추고, 답이 오면 Q&A 를 돌려준다.
예: "숙박 영수증이 보이지 않습니다" → 첨부하겠습니다 / 숙박하지 않았습니다 (+ 기타 직접 입력)
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ValidationInfo, field_validator

from pathfinder.core.hitl import HITLData
from pathfinder.core.state import BaseAgentState
from pathfinder.core.tool import BaseTool, ToolResult


class AskUserQuestionOption(BaseModel):
    label: str
    description: str


class AskUserQuestion(BaseModel):
    question: str
    header: str
    multiSelect: bool
    options: list[AskUserQuestionOption]


class AskUserQuestionPayload(BaseModel):
    questions: list[AskUserQuestion] = []
    answers: list[str] = []

    @field_validator("answers")
    @classmethod
    def validate_answers_length(cls, v: list[str], info: ValidationInfo) -> list[str]:
        if v and len(v) != len(info.data.get("questions", [])):
            raise ValueError("답의 개수는 질문 개수와 같아야 합니다.")
        return v

    def to_content(self) -> str:
        return "\n\n".join(f"{q.question}\n답: {a}" for q, a in zip(self.questions, self.answers))


_OPTION = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "description": "선택지 문구(1~5단어)"},
        "description": {"type": "string", "description": "이 선택지를 고르면 어떻게 되는지"},
    },
    "required": ["label", "description"],
    "additionalProperties": False,
}


class AskUserQuestionTool(BaseTool[BaseAgentState]):
    name = "ask_user"
    description = (
        "접수 단계에서 정보가 빠졌을 때 학생에게 선택지 질문을 한다(예: 영수증 누락, 보고서 합계와 영수증 합계 불일치, "
        "일정 변경 여부 불분명). 학생은 항상 '기타(직접 입력)'를 고를 수 있으므로 그 선택지는 넣지 않는다."
    )
    parameters = {
        "type": "object",
        "properties": {
            "questions": {
                "type": "array", "minItems": 1, "maxItems": 4,
                "items": {
                    "type": "object",
                    "properties": {
                        "question": {"type": "string", "description": "존댓말 질문 문장"},
                        "header": {"type": "string", "description": "짧은 라벨(12자 이내)"},
                        "multiSelect": {"type": "boolean"},
                        "options": {"type": "array", "minItems": 2, "maxItems": 4, "items": _OPTION},
                    },
                    "required": ["question", "header", "multiSelect", "options"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["questions"],
        "additionalProperties": False,
    }

    async def _execute(self, state: BaseAgentState, **kwargs: Any) -> ToolResult:  # noqa: ARG002
        try:
            data = AskUserQuestionPayload.model_validate(
                {"questions": kwargs.get("questions", []), "answers": kwargs.get("answers") or []}
            )
        except Exception as e:  # noqa: BLE001
            return ToolResult(content=f"Error: {e}")
        if not data.answers:
            return ToolResult(
                content="학생 답변 대기",
                hitl_data=HITLData(mode="tool_call", tool_name=self.name, payload=data.model_dump()),
            )
        return ToolResult(content=data.to_content(), artifact=data.answers)
