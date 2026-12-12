"""lec02_01_litellm 패턴: CustomRouter(Router) + init_router, max_fallbacks=2.

모든 LLM 호출은 이 라우터를 거친다. 모델 목록과 폴백은 config/models.yaml 에 둔다.

    from pathfinder.llm.router import get_router
    router = get_router()
    resp = await router.acompletion(model="gpt-4o-mini", messages=[...])
    obj = await router.acompletion_with_response_model(MySchema, model=..., messages=[...])
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any, Type, TypeVar

import litellm
from litellm import Router
from pydantic import BaseModel
from typing_extensions import override

from pathfinder.settings import llm_config, load_yaml

T = TypeVar("T", bound=BaseModel)

STREAMING_RETRY_COUNT = 3
NON_STREAMING_RETRY_COUNT = 3
STREAMING_REQUEST_TIMEOUT = 600

litellm.drop_params = True  # 모델이 지원하지 않는 파라미터(temperature 등)는 버린다


class CustomRouter(Router):
    """스트리밍 재시도/fallback 및 response_model 파싱을 지원하는 확장 Router."""

    @override
    async def acompletion(self, *args, **kwargs):
        if kwargs.get("stream"):
            return await self._acompletion_streaming(*args, **kwargs)
        return await super().acompletion(*args, **kwargs)

    async def _acompletion_streaming(self, **kwargs) -> litellm.CustomStreamWrapper:
        """재시도 + fallback + 첫 청크 검증을 하는 스트리밍 completion."""
        model: str = kwargs.pop("model")
        num_retries: int = kwargs.pop("num_retries", STREAMING_RETRY_COUNT)
        stream_options = {"include_usage": True, **kwargs.pop("stream_options", {})}
        kwargs.pop("stream", None)

        fallbacks = self._prepare_fallbacks(model)
        last_error: Exception | None = None
        for _ in range(num_retries + 1):
            try:
                response = await super().acompletion(
                    model=model,
                    stream=True,
                    stream_options=stream_options,
                    num_retries=0,
                    timeout=STREAMING_REQUEST_TIMEOUT,
                    **copy.deepcopy(kwargs),
                )
                original = response.completion_stream
                first = await self._validate_first_chunk(original)
                return litellm.CustomStreamWrapper(
                    completion_stream=self._wrapper_generator(first, original),
                    model=response.model,
                    custom_llm_provider=response.custom_llm_provider,
                    logging_obj=response.logging_obj,
                )
            except Exception as e:  # noqa: BLE001 — 폴백으로 넘어간다
                last_error = e
                model = fallbacks.pop(0) if fallbacks else model
        raise RuntimeError(f"Failed to get streaming response for {model}") from last_error

    def _prepare_fallbacks(self, model: str) -> list[str]:
        fb = self._get_fallbacks(self.fallbacks, model) if self.fallbacks else [model]
        if len(fb) < STREAMING_RETRY_COUNT:
            fb.append(model)
            fb = fb * (STREAMING_RETRY_COUNT // len(fb) + 1)
        return fb

    @staticmethod
    def _get_fallbacks(fallback_list: list[dict], model: str) -> list[str]:
        for fb in fallback_list:
            models = fb.get(model)
            if models is not None:
                return list(models)
        return []

    @staticmethod
    async def _validate_first_chunk(generator: Any) -> Any:
        async for chunk in generator:
            if chunk and chunk.choices and chunk.choices[0].delta:
                d = chunk.choices[0].delta
                if any(getattr(d, k, None) for k in ("content", "reasoning_content", "thinking_blocks")):
                    return chunk
        raise RuntimeError("Stream ended without a valid chunk")

    @staticmethod
    async def _wrapper_generator(first_chunk: Any, original: Any):
        yield first_chunk
        async for chunk in original:
            yield chunk

    async def acompletion_with_response_model(self, response_model: Type[T], **kwargs) -> T:
        """Pydantic 스키마로 구조화 응답을 받아 파싱한다. 실패하면 재시도."""
        num_retries = kwargs.pop("num_retries", NON_STREAMING_RETRY_COUNT)
        last_error: Exception | None = None
        for _ in range(num_retries + 1):
            try:
                response = await self.acompletion(
                    response_format=response_model, num_retries=0, **kwargs
                )
                content = response.choices[0].message.content or ""
                m = re.search(r"```json\s*(.*?)\s*```", content, re.DOTALL)
                if m:
                    content = m.group(1)
                return response_model(**json.loads(content))
            except Exception as e:  # noqa: BLE001
                last_error = e
        raise RuntimeError(f"Failed to get {response_model.__name__} response") from last_error


def _build_model_list(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """models.yaml 항목에 환경 변수의 키·주소를 채운다. local 항목은 PF_VLLM_BASE가 있을 때만."""
    env = {"OPENAI_API_KEY": llm_config.openai_api_key, "PF_VLLM_BASE": llm_config.vllm_base}
    out = []
    for entry in cfg["model_list"]:
        params = dict(entry["litellm_params"])
        if entry.get("api_key_env"):
            params["api_key"] = env.get(entry["api_key_env"], "") or "missing"
        if entry.get("api_base_env"):
            base = env.get(entry["api_base_env"], "")
            if not base:
                continue
            params["api_base"] = base
            params.setdefault("api_key", "EMPTY")
        out.append({"model_name": entry["model_name"], "litellm_params": params})
    return out


def init_router() -> CustomRouter:
    """config/models.yaml 로 LiteLLM Router를 만든다."""
    cfg = load_yaml("models")
    model_list = _build_model_list(cfg)
    names = {m["model_name"] for m in model_list}
    fallbacks = [
        {k: [m for m in v if m in names]}
        for fb in cfg.get("fallbacks", [])
        for k, v in fb.items()
        if k in names
    ]
    r = cfg.get("router", {})
    return CustomRouter(
        model_list=model_list,
        routing_strategy=r.get("routing_strategy", "simple-shuffle"),
        allowed_fails=r.get("allowed_fails", 3),
        cooldown_time=r.get("cooldown_time", 10),
        max_fallbacks=r.get("max_fallbacks", 2),
        fallbacks=fallbacks,
    )


_router: CustomRouter | None = None


def get_router() -> CustomRouter:
    """프로세스당 하나의 라우터(지연 생성)."""
    global _router
    if _router is None:
        _router = init_router()
    return _router
