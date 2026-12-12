"""lec08_04_cost cache_control.py 패턴: apply_cache_control_blocks.

규칙 원문·결함 정의가 들어 있는 시스템 프롬프트(첫 메시지)와 최신 메시지에 cache_control 을 붙인다.
OpenAI 모델은 프리픽스 캐시가 자동이라 이 표시를 무시하고(litellm.drop_params), Claude 계열에서만 효과가 있다.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any


def apply_cache_control_blocks(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages = deepcopy(messages)
    if not messages:
        return messages
    for msg in messages:
        msg.pop("cache_control", None)
    indices = {0, len(messages) - 1}
    for idx in range(len(messages) - 1, -1, -1):
        m = messages[idx]
        if isinstance(m.get("content"), str) and m.get("role") == "user":
            indices.add(idx)
            break
    for idx in indices:
        messages[idx]["cache_control"] = {"type": "ephemeral"}
    return messages
