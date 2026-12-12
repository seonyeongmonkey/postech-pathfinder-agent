"""lec02_01 config.py 패턴: .env 로딩과 저장소 경로, config/*.yaml 로더."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
TESTSET_100 = DATA_DIR / "testset" / "Pathfinder_정산_테스트셋_100건.xlsx"
REPORTS_DIR = ROOT / "eval" / "reports"

load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class LLMConfig:
    """LLM·관측 관련 환경 변수. 키 값은 로그에 남기지 않는다."""

    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    pf_model: str = os.getenv("PF_MODEL", "")
    pf_verifier_model: str = os.getenv("PF_VERIFIER_MODEL", "")
    vllm_base: str = os.getenv("PF_VLLM_BASE", "")
    langfuse_public_key: str = os.getenv("LANGFUSE_PUBLIC_KEY", "")
    langfuse_secret_key: str = os.getenv("LANGFUSE_SECRET_KEY", "")
    langfuse_host: str = os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com")


llm_config = LLMConfig()


@lru_cache(maxsize=None)
def load_yaml(name: str) -> dict[str, Any]:
    """config/{name}.yaml 을 읽는다. 결과는 캐시되므로 호출자는 수정하지 않는다."""
    with open(CONFIG_DIR / f"{name}.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)
