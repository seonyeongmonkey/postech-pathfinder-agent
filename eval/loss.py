"""품질 손실과 고객 지표(리드타임) 환산. 파라미터는 config/loss.yaml (가정값 포함).

- 품질 손실(담당자 관점): 담당자 시간(분) + 금액(과지급·과소지급). 학생 시간은 넣지 않는다(2026-12-13 결정).
- 리드타임(학생 관점): 제출 → 환급액 확정 일수. 학생 대기를 포함하므로 손실과 섞지 않는다(2026-12-15 결정).

한 건의 판정 결과(예측 판정, 정답 판정, 과지급·과소지급)를 받아 건별 값을 내고, 조건별로 합친다.
정정 1회 = 정정요청 메일 → 학생 재제출 → 담당자 재검토. 재제출에서 지적이 모두 고쳐진다고 본다(단순화).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

LOSS_YAML = Path(__file__).resolve().parents[1] / "config" / "loss.yaml"


@dataclass(frozen=True)
class LossParams:
    baseline_review_min: float = 30
    staff_correction_min: float = 15
    recovery_min: float = 60
    agent_assisted_review_min: float = 10
    queue_days: float = 2
    student_reply_days: float = 3
    staff_recheck_days: float = 1

    @classmethod
    def load(cls, path: str | Path = LOSS_YAML) -> "LossParams":
        d = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        lt = d.get("lead_time", {})
        return cls(
            baseline_review_min=d["baseline_review_min"], staff_correction_min=d["staff_correction_min"],
            recovery_min=d["recovery_min"], agent_assisted_review_min=d["agent_assisted_review_min"],
            queue_days=lt.get("queue_days", 2), student_reply_days=lt.get("student_reply_days", 3),
            staff_recheck_days=lt.get("staff_recheck_days", 1),
        )


@dataclass
class ClaimOutcome:
    claim_id: str
    pred: str                 # 승인 | 정정요청 | 담당자확인
    gold: str
    overpaid: int = 0         # 잘못 더 인정한 금액
    underpaid: int = 0


@dataclass
class LossSummary:
    n: int
    staff_min: float          # 담당자 시간 합 (분)
    staff_min_per_claim: float
    overpaid: int
    underpaid: int
    corrections: int          # 정정 왕복 횟수
    false_approvals: int
    false_corrections: int
    lead_time_days_mean: float
    first_pass_yield: float   # 정정 없이 끝난 건 비율 (1차 통과율)


def corrections_for(o: ClaimOutcome) -> int:
    """정정 왕복 횟수. 정정요청이면 1회(정당하든 아니든). 잘못된 승인은 왕복 없이 끝나지만 환수가 따른다.
    담당자확인은 담당자가 정답대로 처리한다고 보고, 정답이 정정요청이면 1회."""
    if o.pred == "정정요청":
        return 1
    if o.pred == "담당자확인":
        return 1 if o.gold == "정정요청" else 0
    return 0


def lead_time_days(corrections: int, p: LossParams) -> float:
    return p.queue_days + corrections * (p.student_reply_days + p.staff_recheck_days)


def summarize(outcomes: list[ClaimOutcome], review_min: float, p: LossParams | None = None) -> LossSummary:
    p = p or LossParams.load()
    n = len(outcomes)
    corr = [corrections_for(o) for o in outcomes]
    fa = sum(o.pred == "승인" and o.gold != "승인" for o in outcomes)
    fc = sum(o.pred == "정정요청" and o.gold == "승인" for o in outcomes)
    staff = sum(review_min + c * p.staff_correction_min for c in corr) + fa * p.recovery_min
    return LossSummary(
        n=n, staff_min=staff, staff_min_per_claim=staff / n if n else 0.0,
        overpaid=sum(o.overpaid for o in outcomes), underpaid=sum(o.underpaid for o in outcomes),
        corrections=sum(corr), false_approvals=fa, false_corrections=fc,
        lead_time_days_mean=sum(lead_time_days(c, p) for c in corr) / n if n else 0.0,
        first_pass_yield=sum(c == 0 for c in corr) / n if n else 0.0,
    )
