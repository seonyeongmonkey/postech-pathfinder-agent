"""M0 완료 조건 확인: 라우터로 더미 호출 1회, Langfuse 키가 있으면 트레이스 1건.

    python scripts/smoke_llm.py
"""

import asyncio

from pathfinder.llm.model_selector import ModelSelector, TaskType
from pathfinder.llm.observability import ENABLED, flush, observe, setup_langfuse
from pathfinder.llm.router import get_router
from pathfinder.settings import llm_config


@observe(name="pf-smoke")
async def main() -> None:
    model = ModelSelector().select(TaskType.ORCHESTRATION).model
    resp = await get_router().acompletion(
        model=model,
        messages=[{"role": "user", "content": "한 단어로 답하세요: 정산"}],
        max_tokens=10,
    )
    print("model:", resp.model, "| reply:", resp.choices[0].message.content)


if __name__ == "__main__":
    if not llm_config.openai_api_key:
        raise SystemExit(".env 에 OPENAI_API_KEY 가 없습니다. .env.example 을 복사해 채워 주세요.")
    setup_langfuse()
    asyncio.run(main())
    flush()
    print("langfuse trace:", "sent" if ENABLED else "disabled (LANGFUSE_PUBLIC_KEY 없음)")
