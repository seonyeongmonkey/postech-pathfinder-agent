"""lec04_01 BaseAgent 패턴: Think→Act→Observe 루프 (+ lec06_02 HITL 중단·재개).

    agent = await MyAgent.setup(state=..., tools=...)
    await agent.run()

run() → _should_stop() → iteration_count += 1 → _execute_single_step()
_execute_single_step: _hook_pre_llm_call → _call_llm → _hook_post_llm_call(도구 병렬 실행) → _hook_post_step

강의 코드와 다른 점
- 스트리밍 경로는 빼고 논스트리밍만 쓴다(배치 평가와 API 응답에 스트리밍이 필요 없음).
- max_iterations 를 넘으면 MaxIterationError 를 올린다(CLAUDE.md 9장).
- LLM 호출마다 토큰·비용을 state.usage 에 더한다(건당 비용 지표).
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
from abc import ABC, abstractmethod
from typing import Any, Generic, final

from litellm.types.completion import ChatCompletionMessageParam
from typing_extensions import Self

from pathfinder.core.hitl import HITLData
from pathfinder.core.state import TState
from pathfinder.core.tool import BaseTool, ToolResult
from pathfinder.llm.observability import observe
from pathfinder.llm.router import get_router

logger = logging.getLogger(__name__)

MUST_CALL_TOOL = (
    "<SYSTEM_ERROR>도구를 반드시 호출해야 합니다. 텍스트로만 답하지 말고 알맞은 도구를 지금 호출하세요."
    "</SYSTEM_ERROR>"
)


class MaxIterationError(Exception):
    """에이전트가 최대 반복 횟수를 넘었을 때."""


class BaseAgent(ABC, Generic[TState]):
    state: TState
    tools: list[BaseTool]
    max_iterations: int
    max_tokens: int = 4000
    temperature: float | None = 0.0

    @final
    def __init__(self) -> None:
        """직접 부르지 말고 await setup() 을 쓴다."""
        self._initialized = False
        self._current_tool_names: set[str] = set()

    @classmethod
    @abstractmethod
    async def setup(cls, *args: Any, **kwargs: Any) -> Self:
        self = cls()
        if self._initialized:
            raise RuntimeError(f"{cls.__name__}.setup() called on already initialized agent")
        return self

    @property
    def model(self) -> str:
        return self.state.model

    @observe(name="agent_run", capture_input=False, capture_output=False)
    async def run(self) -> None:
        if not self._initialized:
            raise RuntimeError(f"{self.__class__.__name__}.run() called before setup() completed.")
        while not self._should_stop():
            self.state.iteration_count += 1
            await self._execute_single_step()

    def _should_stop(self) -> bool:
        if self.state.hitl_interrupts:
            return True
        if self.state.iteration_count >= self.max_iterations:
            raise MaxIterationError(f"Maximum iterations ({self.max_iterations}) reached")
        return False

    async def _execute_single_step(self) -> None:
        messages = await self._hook_pre_llm_call()
        message = await self._call_llm(messages)
        await self._hook_post_llm_call(message)
        await self._hook_post_step()

    async def _hook_pre_llm_call(self) -> list[ChatCompletionMessageParam]:
        return copy.deepcopy(self.state.working_messages)

    @observe(name="llm_call", as_type="generation", capture_input=False, capture_output=True)
    async def _call_llm(self, messages: list[ChatCompletionMessageParam]) -> dict[str, Any]:
        params = self._build_llm_params(messages)
        response = await get_router().acompletion(**params)
        self._record_usage(response)
        msg = response.choices[0].message
        out: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
        if msg.tool_calls:
            out["tool_calls"] = [
                {"id": tc.id, "type": "function",
                 "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"}}
                for tc in msg.tool_calls
            ]
        return out

    def _build_llm_params(self, messages: list[ChatCompletionMessageParam]) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "tools": [t.to_chat_completion_tool() for t in self.tools],
            "tool_choice": "required",
            "max_tokens": self.max_tokens,
        }
        if self.temperature is not None:
            params["temperature"] = self.temperature
        return params

    def _record_usage(self, response: Any) -> None:
        u = self.state.usage
        u["llm_calls"] += 1
        if getattr(response, "usage", None):
            u["prompt_tokens"] += response.usage.prompt_tokens or 0
            u["completion_tokens"] += response.usage.completion_tokens or 0
        cost = (getattr(response, "_hidden_params", None) or {}).get("response_cost")
        if cost:
            u["cost_usd"] += float(cost)
        # 라우터 폴백으로 다른 모델이 답했는지 알 수 있게 실제 응답 모델을 센다
        actual = getattr(response, "model", None) or "unknown"
        u.setdefault("models", {})
        u["models"][actual] = u["models"].get(actual, 0) + 1
        if self.model not in actual:
            logger.warning("요청 모델 %s 대신 %s 가 응답함(폴백)", self.model, actual)

    async def _hook_post_llm_call(self, message: dict[str, Any]) -> None:
        self._append_message(message)
        if tool_calls := message.get("tool_calls"):
            self._current_tool_names = {tc["function"]["name"] for tc in tool_calls}
            tool_messages, interrupts = await self._execute_tool_calls(tool_calls)
            self._extend_messages(tool_messages)
            self.state.hitl_interrupts = interrupts
        else:
            self._current_tool_names = set()
            self._append_message({"role": "user", "content": MUST_CALL_TOOL})

    async def _hook_post_step(self) -> None:
        """서브클래스: 상태 저장, 로깅 등."""

    @final
    async def _execute_tool_calls(
        self, tool_calls: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], list[HITLData]]:
        """도구 호출을 병렬로 실행하고 HITL 인터럽트를 모은다."""

        async def one(tc: dict[str, Any]) -> ToolResult:
            try:
                args = json.loads(tc["function"]["arguments"] or "{}")
            except json.JSONDecodeError as e:
                return ToolResult(content=f"인자 JSON 오류: {e}")
            return await self._tool_call(tc.get("id", ""), tc["function"]["name"], args)

        results = await asyncio.gather(*(one(tc) for tc in tool_calls))
        messages, interrupts = [], []
        for tc, result in zip(tool_calls, results):
            if result.hitl_data is not None:
                result.hitl_data.tool_call_id = tc.get("id") or ""
                interrupts.append(result.hitl_data)
                continue  # tool message 는 재개할 때 넣는다
            messages.append(self._build_tool_message(tc, result))
        return messages, interrupts

    async def _tool_call(self, tool_call_id: str, name: str, arguments: dict[str, Any]) -> ToolResult:
        tool = self._find_tool_by_name(name)
        if not tool:
            return ToolResult(content=f"Tool {name} not found")
        try:
            return await tool.call(state=self.state, tool_call_id=tool_call_id, arguments=arguments)
        except Exception as e:  # noqa: BLE001 — 오류를 LLM에 돌려주고 다시 시도하게 한다
            return ToolResult(content=str(e))

    def _find_tool_by_name(self, name: str) -> BaseTool | None:
        return next((t for t in self.tools if t.name == name), None)

    @final
    def _build_tool_message(self, tool_call: dict[str, Any], result: ToolResult) -> dict[str, Any]:
        return {"role": "tool", "content": result.content, "tool_call_id": tool_call.get("id") or ""}

    def _append_message(self, message: dict[str, Any]) -> None:
        self.state.messages.append(message)  # type: ignore[arg-type]

    def _extend_messages(self, messages: list[dict[str, Any]]) -> None:
        self.state.messages.extend(messages)  # type: ignore[arg-type]

    async def _resume_hitl(self) -> None:
        """lec06_02: 사람의 응답(payload)을 tool message 로 넣고 인터럽트를 비운다.
        tool_call 모드는 같은 도구를 payload(답 포함)로 다시 실행한 결과를 넣는다."""
        for h in self.state.hitl_interrupts:
            if h.rejected:
                content = f"사용자가 {h.tool_name} 요청을 거부했습니다."
            elif h.mode == "tool_result":
                content = json.dumps(h.payload, ensure_ascii=False)
            else:
                result = await self._tool_call(h.tool_call_id, h.tool_name, h.payload)
                content = result.content
            self._append_message({"role": "tool", "content": content, "tool_call_id": h.tool_call_id})
        self.state.hitl_interrupts = []
