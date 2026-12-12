"""합성 활동계획서 로더 (data/samples/plans.yaml → Plan). M5 후반에 HWP/PDF 계획서 파서가 같은 Plan 을 만든다."""

from __future__ import annotations

from pathlib import Path

import yaml

from pathfinder.domain.models import BudgetRow, Plan
from pathfinder.settings import DATA_DIR

PLANS_YAML = DATA_DIR / "samples" / "plans.yaml"


def plan_from_dict(p: dict) -> Plan:
    p = dict(p)
    if "return" in p:
        p["return_"] = p.pop("return")
    p["budget"] = [BudgetRow(row_no=i, **{k: v for k, v in r.items() if k != "row_no"}) for i, r in enumerate(p["budget"], 1)]
    return Plan.model_validate(p)


def plans_from_yaml_text(text: str) -> dict[str, Plan]:
    data = yaml.safe_load(text)
    if isinstance(data, dict):
        data = [data]
    return {(plan := plan_from_dict(p)).plan_id: plan for p in data}


def load_plans(path: str | Path = PLANS_YAML) -> dict[str, Plan]:
    return plans_from_yaml_text(Path(path).read_text(encoding="utf-8"))
