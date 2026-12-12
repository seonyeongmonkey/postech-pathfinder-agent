from datetime import date
from decimal import Decimal

from pathfinder.domain.decision import compute_allowed, pick_defect, rules_decide
from pathfinder.domain.models import Claim, LineItem, LineJudgement
from pathfinder.tools.fx import FxTable
from pathfinder.tools.inspect_lines import compute_line_calcs

FX = FxTable({("USD", date(2026, 12, 25)): Decimal("1400")})  # 공휴일에도 값이 있어도 D6


def line(no, item="참가비", detail="학회 등록비", krw=100000, ev=True, receipt=None, **kw):
    base = dict(claim_id="T", line_no=no, receipt_no=receipt or f"R{no}", item=item, detail=detail,
                pay_date=date(2026, 11, 2), currency="KRW", amount_foreign=Decimal(krw),
                claimed_krw=krw, has_evidence=ev)
    base.update(kw)
    return LineItem(**base)


def claim(lines, changed=False, reason=None):
    return Claim(claim_id="T", domestic=True, country="대한민국", city="제주",
                 event_start=date(2026, 11, 22), event_end=date(2026, 11, 25),
                 depart=date(2026, 11, 21), return_=date(2026, 11, 26),
                 schedule_changed=changed, reason_doc=reason, lines=lines)


def decide(c):
    return rules_decide(c, compute_line_calcs(c, FX))


def test_priority_order():
    assert pick_defect({"D4", "D1", "D3"}) == "D1"
    assert pick_defect({"D5", "D3"}) == "D3"
    assert pick_defect({"D6", "D5"}) == "D5"
    assert pick_defect({"D2", "D6"}) == "D6"
    assert pick_defect({"D4", "D2"}) == "D2"
    assert pick_defect(set()) == ""


def test_clean_claim_is_approved():
    d = decide(claim([line(1), line(2, "항공료", "김포-제주 왕복 항공권", 175000)]))
    assert d.verdict == "승인" and d.total == 275000


def test_unsupported_beats_missing_evidence():
    d = decide(claim([line(1, "식비", "학회 기간 식비", 30000, ev=False)]))
    assert d.lines[0].defect_code == "D1" and d.total == 0 and d.verdict == "정정요청"
    assert d.lines[0].clause_ids == ["PF-R1"]


def test_duplicate_second_receipt_zero():
    d = decide(claim([line(1, receipt="R1"), line(2, "항공료", "항공권", 50000, receipt="R1")]))
    assert [j.defect_code for j in d.lines] == ["", "D5"]
    assert d.allowed_krw == {1: 100000, 2: 0}


def test_lodging_excess_prorated_or_already_prorated():
    stay = dict(item="숙박비", detail="호텔", check_in=date(2026, 11, 19), check_out=date(2026, 11, 28))
    d = decide(claim([line(1, krw=900000, **stay)]))
    assert d.lines[0].defect_code == "D2" and d.allowed_krw[1] == 500000
    # 학생이 이미 비례 금액만 신청했으면 결함 아님
    d = decide(claim([line(1, krw=900000, claimed_krw=500000, **stay)]))
    assert d.lines[0].defect_code == "" and d.verdict == "승인" and d.total == 500000


def test_amount_mismatch_pays_computed():
    d = decide(claim([line(1, krw=100000, claimed_krw=110000)]))
    assert d.lines[0].defect_code == "D4" and d.allowed_krw[1] == 100000


def test_holiday_and_two_per_room_escalate():
    hol = line(1, "항공료", "항공권", 0, currency="USD", amount_foreign=Decimal(100),
               claimed_krw=140000, pay_date=date(2026, 12, 26))  # 토 → 금 12-25 공휴일
    d = decide(claim([hol, line(2)]))
    assert d.lines[0].defect_code == "D6" and d.allowed_krw[1] == 0 and d.verdict == "담당자확인"
    room = line(1, "숙박비", "호텔", 200000, note="2인 1실 (반씩 부담)",
                check_in=date(2026, 11, 21), check_out=date(2026, 11, 23))
    assert decide(claim([room])).verdict == "담당자확인"


def test_reason_doc_missing_adds_claim_level_d3():
    d = decide(claim([line(1)], changed=True, reason=False))
    assert d.claim_level_defects == ["D3"] and d.verdict == "정정요청" and d.total == 100000
    assert decide(claim([line(1)], changed=True, reason=True)).verdict == "승인"


def test_limit_caps_total_and_adds_d5():
    d = decide(claim([line(1, "항공료", "항공권", 2500000), line(2, krw=600000)]))
    assert d.subtotal == 3100000 and d.total == 3000000
    assert d.claim_level_defects == ["D5"] and d.verdict == "정정요청"


def test_llm_judgement_amounts_come_from_code():
    """LLM이 고른 결함 코드만으로 금액이 정해진다: 숙박 초과인데 결함 없음이라 해도 비례 금액만."""
    stay = line(1, "숙박비", "호텔", 900000, check_in=date(2026, 11, 19), check_out=date(2026, 11, 28))
    c = claim([stay])
    calcs = compute_line_calcs(c, FX)
    d = compute_allowed(c, calcs, [LineJudgement(line_no=1, category="숙박비", defect_code="")])
    assert d.allowed_krw[1] == 500000
