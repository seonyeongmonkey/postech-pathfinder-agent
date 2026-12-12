"""검토 품질 지표 (CLAUDE.md 5장, 12장).

판정 정확도, 잘못된 승인(2종)·잘못된 정정요청(1종), 결함 코드별 P/R, 분류 정확도,
인정 금액 오차, 근거 인용 정확도, 담당자확인 비율.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from pathfinder.domain.models import Decision
from pathfinder.domain.rules import Rules
from pathfinder.parsers.testset import GoldClaim, GoldLine

CODES = ["D1", "D2", "D3", "D4", "D5", "D6"]
VERDICTS = ["승인", "정정요청", "담당자확인"]


@dataclass
class ClaimRow:
    claim_id: str
    set_name: str
    decision: Decision
    gold: GoldClaim
    gold_lines: list[GoldLine]


def _pr(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    return {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": r}


def compute_metrics(rows: list[ClaimRow], rules: Rules) -> dict:
    n = len(rows)
    confusion = Counter((r.gold.verdict, r.decision.verdict) for r in rows)
    correct = sum(v for (g, p), v in confusion.items() if g == p)
    false_approve = [r.claim_id for r in rows if r.decision.verdict == "승인" and r.gold.verdict != "승인"]
    false_correct = [r.claim_id for r in rows if r.decision.verdict == "정정요청" and r.gold.verdict == "승인"]
    missed_escalation = [
        r.claim_id for r in rows if r.gold.verdict == "담당자확인" and r.decision.verdict != "담당자확인"
    ]

    # 항목 단위
    code_cnt = {c: Counter() for c in CODES}
    n_lines = cat_ok = allowed_ok = 0
    cited = cite_ok = 0
    for r in rows:
        judg = {j.line_no: j for j in r.decision.lines}
        for g in r.gold_lines:
            j = judg[g.line_no]
            n_lines += 1
            cat_ok += j.category == g.category
            allowed_ok += r.decision.allowed_krw[g.line_no] == g.allowed_krw
            for c in CODES:
                p, t = j.defect_code == c, g.defect_code == c
                code_cnt[c]["tp" if p and t else "fp" if p else "fn" if t else "tn"] += 1
            if j.defect_code:
                cited += 1
                allowed_clauses = set(rules.defect_clauses.get(j.defect_code, []))
                cite_ok += bool(j.clause_ids) and set(j.clause_ids) <= allowed_clauses

    # 신청건 단위 금액 (D6 건은 담당자 결정 대기라 금액 채점에서 제외한 값도 함께)
    total_ok = sum(r.decision.total == r.gold.total for r in rows)
    abs_err = sum(abs(r.decision.total - r.gold.total) for r in rows)
    non_d6 = [r for r in rows if r.gold.verdict != "담당자확인"]
    total_ok_non_d6 = sum(r.decision.total == r.gold.total for r in non_d6)
    defect_set_ok = sum(r.decision.defect_codes() == r.gold.defect_set for r in rows)
    over_pay = sum(max(0, r.decision.total - r.gold.total) for r in rows)
    under_pay = sum(max(0, r.gold.total - r.decision.total) for r in rows)

    pred_counts = Counter(r.decision.verdict for r in rows)
    return {
        "n_claims": n,
        "verdict_accuracy": correct / n if n else None,
        "verdict_correct": correct,
        "confusion": {g: {p: confusion.get((g, p), 0) for p in VERDICTS} for g in VERDICTS},
        "false_approvals": len(false_approve),
        "false_approval_rate": len(false_approve) / n if n else None,
        "false_approval_ids": false_approve,
        "false_corrections": len(false_correct),
        "false_correction_rate": len(false_correct) / n if n else None,
        "false_correction_ids": false_correct,
        "missed_escalation_ids": missed_escalation,
        "staff_check_ratio": pred_counts.get("담당자확인", 0) / n if n else None,
        "pred_verdicts": dict(pred_counts),
        "defect_set_match": defect_set_ok,
        "n_lines": n_lines,
        "category_accuracy": cat_ok / n_lines if n_lines else None,
        "line_allowed_exact": allowed_ok / n_lines if n_lines else None,
        "defect_code_pr": {c: _pr(v["tp"], v["fp"], v["fn"]) for c, v in code_cnt.items()},
        "citation_accuracy": cite_ok / cited if cited else None,
        "total_exact_rate": total_ok / n if n else None,
        "total_exact_rate_excl_d6": total_ok_non_d6 / len(non_d6) if non_d6 else None,
        "total_abs_error_krw": abs_err,
        "over_payment_krw": over_pay,
        "under_payment_krw": under_pay,
    }
