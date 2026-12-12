"""lec06_02_hitl / lec07_02_ask_user 패턴: HITLData.

도구가 사람의 입력이 필요할 때 ToolResult(hitl_data=HITLData(...))를 돌려주면 에이전트가 멈춘다.
- tool_result 모드: 사람이 도구 결과를 직접 준다(담당자 승인·수정·반려). payload 를 덮어써서 재개.
- tool_call 모드: 도구를 사람의 답으로 다시 실행한다(AskUserQuestion: payload["answers"]).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel


class HITLData(BaseModel):
    mode: Literal["tool_result", "tool_call"]
    tool_name: str
    tool_call_id: str = ""  # 에이전트가 LLM 응답에서 채운다
    payload: dict[str, Any]
    rejected: bool = False
