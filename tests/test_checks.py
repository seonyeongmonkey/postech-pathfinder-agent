from datetime import date
from decimal import Decimal

from pathfinder.domain.models import LineItem
from pathfinder.domain.rules import load_rules
from pathfinder.tools import checks


def _line(no, receipt):
    return LineItem(claim_id="T", line_no=no, receipt_no=receipt, item="참가비", detail="x",
                    pay_date=date(2026, 11, 2), currency="KRW", amount_foreign=Decimal(1),
                    claimed_krw=1, has_evidence=True)


def test_column_name_is_not_trusted_for_transport():
    assert checks.classify_item("국내교통비", "뉴욕 지하철 7일권")[0] == "현지교통비"
    assert checks.classify_item("교통비", "간사이공항-호텔 택시")[0] == "현지교통비"
    assert checks.classify_item("현지교통비", "포항-인천공항 리무진 버스 왕복")[0] == "국내교통비"
    # PF-R1: 도착지 택시는 국내 지명이 있어도 현지교통비
    assert checks.classify_item("국내교통비", "제주공항-숙소 택시")[0] == "현지교통비"
    assert checks.classify_item("기타", "김포공항 택시")[0] == "현지교통비"


def test_etc_column_classified_by_detail():
    assert checks.classify_item("기타", "레스토랑 (학회 동료와 저녁)")[0] == "식비"
    assert checks.classify_item("기타", "ESTA(비자) 발급 수수료")[0] == "비자수수료"
    assert checks.classify_item("기타", "학회 갈라디너 포함 등록비")[0] == "참가비"
    assert checks.classify_item("등록비", "학회 등록비")[0] == "참가비"
    assert checks.classify_item("기타", "기념품")[0] == "기타"


def test_strict_rules_keep_etc_as_etc():
    strict = load_rules(strict=True)
    assert checks.classify_item("기타", "학회 갈라디너 포함 등록비", strict)[0] == "기타"


def test_supported_items():
    assert checks.is_supported("국내교통비")
    assert not checks.is_supported("식비")
    assert not checks.is_supported("현지교통비")


def test_holiday_and_undecided_note():
    assert checks.is_holiday(date(2026, 12, 25))
    assert not checks.is_holiday(date(2026, 12, 24))
    assert not checks.is_holiday(None)
    assert checks.undecided_note("2인 1실 (동행 학생과 반씩 부담)") == "2인 1실"
    assert checks.undecided_note(None) is None


def test_duplicate_second_and_later_only():
    lines = [_line(1, "R1"), _line(2, "R2"), _line(3, "R1"), _line(4, "R1")]
    assert checks.duplicate_receipts(lines) == {3, 4}
