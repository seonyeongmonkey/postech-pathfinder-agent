"""lec04_01 BaseTool·ToolResult 패턴 (+ lec06_02 hitl_data).

ToolResult.content 는 LLM이 읽는 요약, artifact 는 계산 결과 객체(검증자·리포트가 재사용).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Generic

from litellm import ChatCompletionToolParam, ChatCompletionToolParamFunctionChunk
from pydantic import BaseModel

from pathfinder.core.hitl import HITLData
from pathfinder.core.state import TState
from pathfinder.llm.observability import observe


class ToolResult(BaseModel):
    content: str
    artifact: Any = None
    hitl_data: HITLData | None = None


class BaseTool(ABC, Generic[TState]):
    name: str
    description: str
    parameters: dict[str, Any]
    strict: bool = True

    @observe(name="tool_call", capture_input=False, capture_output=False)
    async def call(self, state: TState, tool_call_id: str, arguments: dict[str, Any]) -> ToolResult:
        try:
            arguments = await self._pre_execute_hook(state, arguments)
            result = await self._execute(state, tool_call_id=tool_call_id, **arguments)
            if not isinstance(result, ToolResult):
                raise TypeError(f"Tool {self.name} returned {type(result).__name__}, expected ToolResult")
            await self._post_execute_hook(state, result)
            return result
        except Exception as e:
            raise Exception(f"Error calling tool {self.name}: {e}") from e

    async def _pre_execute_hook(self, state: TState, arguments: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG002
        """상태 의존 인자 주입 (예: claim_id 고정)."""
        return arguments

    async def _post_execute_hook(self, state: TState, result: ToolResult) -> None:  # noqa: ARG002
        """실행 후 상태 갱신."""

    @abstractmethod
    async def _execute(self, state: TState, **kwargs: Any) -> ToolResult: ...

    def to_chat_completion_tool(self) -> ChatCompletionToolParam:
        return ChatCompletionToolParam(
            type="function",
            function=ChatCompletionToolParamFunctionChunk(
                name=self.name,
                description=self.description,
                parameters=self.parameters,
                strict=self.strict,
            ),
        )
