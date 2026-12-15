"""제출 전 사전 점검의 상한 측정: 에이전트가 지적한 결함을 학생이 모두 고쳤다면 1차 통과율이 얼마가 되는가.

    python -m eval.precheck

LLM을 부르지 않는다. 저장된 C 조건 판정(decisions.jsonl)의 지적을 그대로 쓰고, 고친 신청을 정답 분류 + 규칙 엔진으로 다시 판정한다.
'상한'인 이유: 모든 학생이 사전 점검을 쓰고(사용률 100%), 지적을 모두 따른다(수정률 100%)고 본다.

학생이 고치는 방법 (에이전트가 붙인 결함 코드 기준)
- D1 미포함 항목, D5 중복: 그 줄을 뺀다.
- D2 개인 일정 숙박: 신청 금액을 비례 금액으로 고친다.  D4 금액·환율: 신청 금액을 계산 원화로 고친다.
- D3 증빙 누락: 증빙을 첨부한다(영수증을 갖고 있다고 가정). 사유서 누락도 첨부한다고 본다.
- D6 규칙 미정: 학생이 고칠 수 없다. 담당자확인으로 남는다.
에이전트가 잘못 지적한 줄도 학생은 그대로 따른다고 본다(정상 줄을 빼면 그 금액은 학생 손해로 센다).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from eval.freetext_set import build_freetext_set
from pathfinder.domain.decision import rules_decide
from pathfinder.domain.models import Claim
from pathfinder.domain.rules import load_rules
from pathfinder.parsers.testset import GOLD_CATEGORY_ALIASES, TestSet, load_testset
from pathfinder.tools.inspect_lines import compute_line_calcs

REPORTS = Path(__file__).resolve().parent / "reports"


@dataclass
class PrecheckResult:
    name: str
    n: int
    fpy_before: float        # 정답 승인 비율 (정정 없이 끝나는 건)
    fpy_after: float         # 지적을 모두 고친 뒤 정답 판정이 승인인 비율
    still_correction: list[str]   # 고친 뒤에도 정정요청으로 남는 신청 (에이전트가 놓친 결함)
    still_staff: list[str]        # 담당자확인으로 남는 신청 (규칙 미정)
    wrongly_removed_krw: int      # 잘못 지적받아 뺀 정상 줄의 금액 (학생 손해)
    wrongly_removed: list[str]


def _gold_verdict(ts: TestSet, claim: Claim, gold_cat: dict[int, str], rules) -> str:
    calcs = compute_line_calcs(claim, ts.fx, rules)
    for no, cat in gold_cat.items():
        if no in calcs:
            calcs[no].category_hint = GOLD_CATEGORY_ALIASES.get(cat, cat)
    return rules_decide(claim, calcs, rules).verdict


def apply_fixes(ts: TestSet, claim: Claim, decision: dict, rules) -> tuple[Claim, int]:
    """에이전트 판정의 지적대로 고친 신청과, 잘못 뺀 정상 줄 금액."""
    calcs = compute_line_calcs(claim, ts.fx, rules)
    code = {j["line_no"]: j["defect_code"] for j in decision["lines"]}
    lines, lost = [], 0
    for l in claim.lines:
        d, c = code.get(l.line_no, ""), calcs[l.line_no]
        if d in ("D1", "D5"):
            lost += ts.gold_lines[(claim.claim_id, l.line_no)].allowed_krw   # 정상 줄이었다면 인정됐을 금액
            continue
        upd = {}
        if d == "D2" and c.prorated_krw is not None:
            upd["claimed_krw"] = c.prorated_krw
        elif d == "D4" and c.correct_krw is not None:
            upd["claimed_krw"] = c.correct_krw
        elif d == "D3":
            upd["has_evidence"] = True
        lines.append(l.model_copy(update=upd))
    fixed = claim.model_copy(update={"lines": lines})
    if "D3" in decision.get("claim_level_defects", []) and claim.schedule_changed:
        fixed = fixed.model_copy(update={"reason_doc": True})
    return fixed, lost


def measure(name: str, ts: TestSet, decisions_path: Path) -> PrecheckResult:
    rules = load_rules()
    dec = {json.loads(l)["claim_id"]: json.loads(l)["decision"] for l in open(decisions_path, encoding="utf-8")}
    n = len(ts.claims)
    before = sum(ts.gold_claims[c.claim_id].verdict == "승인" for c in ts.claims)
    after, corr, staff, lost_sum, lost_ids = 0, [], [], 0, []
    for c in ts.claims:
        fixed, lost = apply_fixes(ts, c, dec[c.claim_id], rules)
        gold_cat = {l.line_no: ts.gold_lines[(c.claim_id, l.line_no)].category for l in fixed.lines}
        v = _gold_verdict(ts, fixed, gold_cat, rules)
        after += v == "승인"
        if v == "정정요청":
            corr.append(c.claim_id)
        elif v == "담당자확인":
            staff.append(c.claim_id)
        if lost:
            lost_sum += lost
            lost_ids.append(c.claim_id)
    return PrecheckResult(name, n, before / n, after / n, corr, staff, lost_sum, lost_ids)


def latest(pattern: str) -> Path:
    return sorted(REPORTS.glob(pattern))[-1]


def run_all() -> list[PrecheckResult]:
    return [
        measure("합성 100건", load_testset(), latest("verifier_t0.7_*_blind_all_*_decisions.jsonl")),
        measure("자유 서술 25건", build_freetext_set(), latest("verifier_t0.7_*_blind_freetext_*_decisions.jsonl")),
    ]


def render(results: list[PrecheckResult]) -> list[str]:
    out = []
    for r in results:
        s = (f"- {r.name}: 1차 통과율 {r.fpy_before:.0%} → {r.fpy_after:.0%}. 고친 뒤에도 정정요청으로 남는 신청 "
             f"{len(r.still_correction)}건{' (' + ', '.join(r.still_correction) + ')' if r.still_correction else ''}, "
             f"규칙 미정으로 담당자확인에 남는 신청 {len(r.still_staff)}건")
        if r.wrongly_removed_krw:
            s += f", 잘못 지적받아 뺀 정상 금액 {r.wrongly_removed_krw:,}원 ({', '.join(r.wrongly_removed)})"
        out.append(s + ".")
    return out


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(render(run_all())))
