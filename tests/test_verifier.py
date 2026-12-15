"""검증자 코드 검증: 오염된 승인 적발, 정답 판정 통과, 재판정 피드백 (LLM 없이)."""

import asyncio
from datetime import date
from decimal import Decimal

from pathfinder.agents.verifier.evaluator import ClaimVerifier, code_check
from pathfinder.domain.decision import compute_allowed, rules_decide
from pathfinder.domain.models import Claim, LineItem
from pathfinder.tools.fx import FxTable
from pathfinder.tools.inspect_lines import compute_line_calcs


def _claim():
    def line(no, item, detail, krw, receipt=None, ev=True):
        return LineItem(claim_id="T", line_no=no, receipt_no=receipt or f"R{no}", item=item, detail=detail,
                        pay_date=date(2026, 11, 2), currency="KRW", amount_foreign=Decimal(krw),
                        claimed_krw=krw, has_evidence=ev)

    lines = [line(1, "참가비", "학회 등록비", 100000), line(2, "항공료", "김포-제주 항공권", 150000),
             line(3, "기타", "학회 기간 식비", 30000), line(4, "참가비", "학회 등록비", 100000, receipt="R1")]
    c = Claim(claim_id="T", domestic=True, country="대한민국", city="제주", event_start=date(2026, 11, 22),
              event_end=date(2026, 11, 25), depart=date(2026, 11, 21), return_=date(2026, 11, 26),
              schedule_changed=False, reason_doc=None, lines=lines)
    return c, compute_line_calcs(c, FxTable({}))


def test_correct_decision_passes_code_check():
    c, calcs = _claim()
    score, hard, issues = code_check(c, calcs, rules_decide(c, calcs))
    assert score == 1.0 and not hard and issues == []


def test_corrupted_approval_is_hard_fail_regardless_of_score():
    c, calcs = _claim()
    good = rules_decide(c, calcs)
    lines = [j.model_copy(update={"defect_code": "", "clause_ids": [], "message": ""}) for j in good.lines]
    bad = compute_allowed(c, calcs, lines)
    assert bad.verdict == "승인"
    v = asyncio.run(ClaimVerifier(use_llm=False, threshold=0.0).evaluate(c, calcs, bad))
    assert v.hard_fail and not v.passed  # 임계값 0이어도 실패
    assert "[하드 실패]" in v.feedback


def test_wrong_line_lowers_score_and_feedback_names_line():
    c, calcs = _claim()
    good = rules_decide(c, calcs)
    lines = [j.model_copy() for j in good.lines]
    lines[0] = lines[0].model_copy(update={"defect_code": "D5", "clause_ids": ["PF-R6"]})  # 첫 청구에 D5
    bad = compute_allowed(c, calcs, lines)
    score, hard, issues = code_check(c, calcs, bad)
    assert not hard and score < 1.0
    assert [(i.line_no, i.expected) for i in issues] == [(1, "")]
    # PRD 규칙은 통과, 엄격 규칙은 실패
    prd = asyncio.run(ClaimVerifier(use_llm=False, fail_on_code_issue=False).evaluate(c, calcs, bad))
    strict = asyncio.run(ClaimVerifier(use_llm=False).evaluate(c, calcs, bad))  # 기본값: 코드 불일치 시 실패
    assert prd.passed and not strict.passed
    assert "#1 결함 코드" in strict.feedback


def test_category_flip_flagged():
    c, calcs = _claim()
    good = rules_decide(c, calcs)
    lines = [j.model_copy() for j in good.lines]
    lines[2] = lines[2].model_copy(update={"category": "참가비", "defect_code": "", "clause_ids": []})
    _, _, issues = code_check(c, calcs, compute_allowed(c, calcs, lines))
    assert any(i.line_no == 3 and i.kind == "분류" for i in issues)


def test_stricter_category_is_flag_not_issue():
    """규칙은 칸 이름으로 지원(참가비)이라 보지만 LLM이 내역으로 미지원이라 본 줄: 재판정하지 않고 담당자 표시."""
    from pathfinder.agents.verifier.evaluator import category_flags

    c, calcs = _claim()
    good = rules_decide(c, calcs)
    lines = [j.model_copy() for j in good.lines]
    lines[0] = lines[0].model_copy(update={"category": "기타", "defect_code": "D1", "clause_ids": ["PF-R1"]})
    d = compute_allowed(c, calcs, lines)
    score, hard, issues = code_check(c, calcs, d)
    assert issues == [] and not hard and score == 1.0
    assert [(f.line_no, f.kind) for f in category_flags(c, calcs, d)] == [(1, "분류 확인 필요")]
    v = asyncio.run(ClaimVerifier(use_llm=False).evaluate(c, calcs, d))
    assert v.passed and len(v.category_flags) == 1


def test_blind_category_is_reference_both_directions():
    """칸 가림 분류가 있으면 그것이 분류 기준이다: 지원↔미지원이 어긋나면 양방향 불일치, 승인이면 하드 실패."""
    c, calcs = _claim()
    good = rules_decide(c, calcs)
    for no in calcs:
        calcs[no].blind_category = {1: "참가비", 2: "기타", 3: "참가비", 4: "참가비"}[no]
    _, hard, issues = code_check(c, calcs, good)
    kinds = {(i.line_no, i.kind) for i in issues}
    assert (2, "분류") in kinds          # 판정 항공료(지원) vs 칸 가림 기타(미지원)
    assert (3, "분류(칸 가림)") in kinds  # 판정 기타(미지원) vs 칸 가림 참가비(지원)
    assert not hard                      # 정정요청 초안이므로 하드 실패는 아님

    for no in calcs:                     # 칸 가림이 판정과 같으면 규칙 분류와 달라도 불일치가 아니다
        calcs[no].blind_category = next(j.category for j in good.lines if j.line_no == no)
    assert code_check(c, calcs, good)[2] == []
