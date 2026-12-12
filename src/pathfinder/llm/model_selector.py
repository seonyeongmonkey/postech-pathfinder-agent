"""lec08_04_cost 패턴: TaskType enum, ModelConfig, ModelSelector.select(task_type).

판정(ORCHESTRATION)과 검증(EVALUATION)은 서로 다른 모델을 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from pathfinder.settings import llm_config, load_yaml


class TaskType(str, Enum):
    ORCHESTRATION = "orchestration"  # 판정 에이전트(ReAct)
    EVALUATION = "evaluation"        # 검증자 LLM 루브릭
    GENERATION = "generation"        # 학생 안내·담당자 요약·보고서
    EXTRACTION = "extraction"        # PDF 영수증 필드 추출


@dataclass
class ModelConfig:
    model: str
    max_tokens: int
    reasoning_budget: int | None = None


class ModelSelector:
    def __init__(self, model_map: dict[TaskType, ModelConfig] | None = None) -> None:
        self.model_map = model_map or self._default_map()

    @staticmethod
    def _default_map() -> dict[TaskType, ModelConfig]:
        cfg = load_yaml("models")["task_models"]
        m = {TaskType(k): ModelConfig(**v) for k, v in cfg.items()}
        if llm_config.pf_model:
            m[TaskType.ORCHESTRATION].model = llm_config.pf_model
        if llm_config.pf_verifier_model:
            m[TaskType.EVALUATION].model = llm_config.pf_verifier_model
        return m

    def select(self, task_type: TaskType) -> ModelConfig:
        return self.model_map[task_type]
