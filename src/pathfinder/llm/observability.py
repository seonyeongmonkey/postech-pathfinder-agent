"""lec02_02_langfuse 패턴: setup_langfuse + @observe.

LANGFUSE_PUBLIC_KEY 가 있을 때만 켠다. 키가 없으면 observe 는 아무것도 하지 않는 데코레이터다.
Langfuse 클라우드에는 합성 데이터만 보낸다(CLAUDE.md 15장).

강의 코드는 langfuse v2(`langfuse.decorators`)를 썼고, 여기서는 v3 이상(`from langfuse import observe`)을 쓴다.
"""

from __future__ import annotations

from typing import Any, Callable

from pathfinder.settings import llm_config

ENABLED = bool(llm_config.langfuse_public_key and llm_config.langfuse_secret_key)

__all__ = ["ENABLED", "setup_langfuse", "observe", "flush", "auth_check"]


if ENABLED:
    from langfuse import Langfuse, get_client
    from langfuse import observe as _lf_observe

    def observe(*args: Any, **kwargs: Any) -> Callable:
        return _lf_observe(*args, **kwargs)

    def setup_langfuse() -> "Langfuse | None":
        """Langfuse 클라이언트를 초기화한다.

        LiteLLM 의 langfuse_otel 콜백은 litellm[proxy] 가 있어야 동작해서 쓰지 않는다.
        LLM 호출 기록은 M2에서 _call_llm 에 @observe(as_type="generation") 를 붙여 남긴다.
        """
        return Langfuse(
            public_key=llm_config.langfuse_public_key,
            secret_key=llm_config.langfuse_secret_key,
            host=llm_config.langfuse_host,
        )

    def auth_check() -> bool:
        """키·호스트가 맞는지 서버에 확인한다."""
        try:
            return bool(get_client().auth_check())
        except Exception:  # noqa: BLE001
            return False

    def flush() -> None:
        get_client().flush()

else:

    def observe(*args: Any, **kwargs: Any) -> Callable:
        """키가 없을 때의 no-op. @observe 와 @observe(...) 둘 다 지원한다."""
        if args and callable(args[0]) and not kwargs:
            return args[0]

        return lambda fn: fn

    def setup_langfuse() -> None:
        return None

    def auth_check() -> bool:
        return False

    def flush() -> None:
        return None
