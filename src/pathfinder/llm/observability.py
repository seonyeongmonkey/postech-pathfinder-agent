"""lec02_02_langfuse 패턴: setup_langfuse + @observe.

LANGFUSE_PUBLIC_KEY 가 있을 때만 켠다. 키가 없으면 observe 는 아무것도 하지 않는 데코레이터다.
Langfuse 클라우드에는 합성 데이터만 보낸다(CLAUDE.md 15장).

강의 코드는 langfuse v2(`langfuse.decorators`)를 썼고, 여기서는 v3 이상(`from langfuse import observe`)을 쓴다.
"""

from __future__ import annotations

from typing import Any, Callable

from pathfinder.settings import llm_config

ENABLED = bool(llm_config.langfuse_public_key and llm_config.langfuse_secret_key)

__all__ = ["ENABLED", "setup_langfuse", "observe", "flush"]


if ENABLED:
    from langfuse import Langfuse, get_client
    from langfuse import observe as _lf_observe

    def observe(*args: Any, **kwargs: Any) -> Callable:
        return _lf_observe(*args, **kwargs)

    def setup_langfuse() -> "Langfuse | None":
        """Langfuse 클라이언트를 초기화하고 LiteLLM 호출도 트레이싱하도록 콜백을 건다."""
        import litellm

        client = Langfuse(
            public_key=llm_config.langfuse_public_key,
            secret_key=llm_config.langfuse_secret_key,
            host=llm_config.langfuse_host,
        )
        if "langfuse_otel" not in (litellm.callbacks or []):
            litellm.callbacks = [*(litellm.callbacks or []), "langfuse_otel"]
        return client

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

    def flush() -> None:
        return None
