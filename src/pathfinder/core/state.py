"""lec04_01 BaseAgentState 패턴: model, messages, iteration_count, working_messages.

lec06_02 의 hitl_interrupts 와, 비용·토큰 집계(usage, lec08_04 비용 측정용)를 더했다.
"""

from __future__ import annotations

import warnings
from typing import Any, TypeVar

warnings.filterwarnings("ignore", message="Pydantic serializer warnings")

from litellm.types.completion import ChatCompletionMessageParam  # noqa: E402
from pydantic import BaseModel, Field, SkipValidation  # noqa: E402
from typing_extensions import Annotated  # noqa: E402

from pathfinder.core.hitl import HITLData  # noqa: E402
from pathfinder.llm.model_selector import ModelSelector, TaskType  # noqa: E402


def _default_model() -> str:
    return ModelSelector().select(TaskType.ORCHESTRATION).model


class BaseAgentState(BaseModel):
    model: str = Field(default_factory=_default_model)
    messages: Annotated[list[ChatCompletionMessageParam], SkipValidation] = Field(default_factory=list)
    iteration_count: int = 0
    hitl_interrupts: list[HITLData] = Field(default_factory=list)
    usage: dict[str, Any] = Field(
        default_factory=lambda: {"llm_calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}
    )

    @property
    def working_messages(self) -> list[ChatCompletionMessageParam]:
        """LLM에 보낼 메시지. 컨텍스트 압축(lec08_05)을 켜면 여기서 줄인다."""
        return self.messages


TState = TypeVar("TState", bound=BaseAgentState)
