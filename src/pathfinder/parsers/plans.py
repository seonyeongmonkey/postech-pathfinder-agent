"""합성 활동계획서 로더 (data/samples/plans.yaml → Plan). M5 후반에 HWP/PDF 계획서 파서가 같은 Plan 을 만든다."""

from __future__ import annotations

from pathlib import Path

import yaml

from pathfinder.domain.models import BudgetRow, Plan
from pathfinder.settings import DATA_DIR

PLANS_YAML = DATA_DIR / "samples" / "plans.yaml"


def load_plans(path: str | Path = PLANS_YAML) -> dict[str, Plan]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    plans = {}
    for p in data:
        p = dict(p)
        p["return_"] = p.pop("return")
        p["budget"] = [BudgetRow(row_no=i, **r) for i, r in enumerate(p["budget"], 1)]
        plan = Plan.model_validate(p)
        plans[plan.plan_id] = plan
    return plans
