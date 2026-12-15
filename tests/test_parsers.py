"""활동보고서·계획서 PDF/HWP 파서 (parsers/forms.py). 합성 문서만 쓴다."""

from datetime import date
from pathlib import Path

import pytest

from pathfinder.agents.intake.checks import detect_intake_issues
from pathfinder.parsers.forms import (
    checked_option, parse_cost_rows, parse_dates, parse_form, parse_won, plan_dict, read_xhtml_tables,
    report_claim_head,
)
from pathfinder.parsers.plans import load_plans, plan_from_dict
from pathfinder.parsers.testset import load_testset

DOCS = Path(__file__).resolve().parents[1] / "data" / "samples" / "docs"

# hwp5html 이 만드는 xhtml 과 같은 구조 (체크 기호 , 줄바꿈 \r, 묶음 머리 줄)
XHTML = """<html xmlns="http://www.w3.org/1999/xhtml"><body>
<table>
<tr><td>활동구분\r</td><td> □ 국외        국내\r</td></tr>
<tr><td>활동내용\r(행사명)\r</td><td>가상 학술대회 2026\r</td></tr>
<tr><td>활동기간\r</td><td>2026.12.5 (토요일) ~  2026.12.6 (일요일) ( 2 일) \r</td></tr>
<tr><td>활동 국가/지역 및 기관</td><td>활동국가</td><td>대한민국</td><td>활동지역</td><td>제주</td></tr>
<tr><td>소요비용</td><td>331,000원</td></tr>
</table>
<table>
<tr><td>비목 번호</td><td>구분 비목</td><td>산출내역</td><td>소요비용 (원)</td><td>비고</td></tr>
<tr><td>1</td><td>교통비</td><td></td><td></td><td></td></tr>
<tr><td></td><td>가) 항공료</td><td>김포-제주 왕복</td><td>180,000원</td><td></td></tr>
<tr><td></td><td>나) 현지교통비</td><td>제주공항-숙소 택시</td><td>21,000원</td><td></td></tr>
<tr><td>2</td><td>숙식비</td><td></td><td></td><td></td></tr>
<tr><td></td><td>가) 숙박비</td><td>호텔 1박</td><td>130,000원</td><td></td></tr>
<tr><td colspan="3">활동비 총액</td><td>331,000원</td><td></td></tr>
</table></body></html>"""


def test_value_helpers():
    assert parse_dates("2026.11.9 (월요일) ~ 2026.11.10") == [date(2026, 11, 9), date(2026, 11, 10)]
    assert parse_dates("2026년 9월 17일") == [date(2026, 9, 17)]
    assert parse_won("1,234,500원") == 1234500 and parse_won("-120,000") == -120000 and parse_won("") is None
    assert checked_option(" □ 국외  국내", ("국외", "국내")) == "국내"
    assert checked_option("■ 국외   □ 국내", ("국외", "국내")) == "국외"
    assert checked_option("□ 국외 □ 국내", ("국외", "국내")) is None


def test_hwp_style_xhtml_skips_group_heads():
    raw = read_xhtml_tables(XHTML)
    rows, total, warn = parse_cost_rows(raw)
    assert [r.label for r in rows] == ["항공료", "현지교통비", "숙박비"]   # '1 교통비', '2 숙식비' 건너뜀
    assert total == 331000 and sum(r.amount_krw for r in rows) == total and not warn
    doc = parse_form("x.xhtml", XHTML.encode("utf-8"))
    h = doc.header
    assert h.domestic is True and h.title == "가상 학술대회 2026"
    assert (h.start, h.end, h.country, h.city) == (date(2026, 12, 5), date(2026, 12, 6), "대한민국", "제주")


@pytest.mark.parametrize("cid", ["PF-015", "PF-016", "PF-025"])
def test_report_pdf_matches_receipts(cid):
    claim = next(c for c in load_testset().claims if c.claim_id == cid)
    doc = parse_form(f"활동보고서_{cid}.pdf", (DOCS / f"활동보고서_{cid}.pdf").read_bytes())
    assert not doc.warnings
    assert doc.total_krw == sum(l.claimed_krw for l in claim.lines)
    head = report_claim_head(doc, cid)
    assert head["활동구분"] == ("국내" if claim.domestic else "해외")
    assert (head["학회 시작일"], head["학회 종료일"], head["도시"]) == (claim.event_start, claim.event_end, claim.city)
    assert not detect_intake_issues(claim, doc.total_krw) or all(i.kind != "total_mismatch"
                                                                 for i in detect_intake_issues(claim, doc.total_krw))


def test_report_total_mismatch_is_asked_at_intake():
    claim = next(c for c in load_testset().claims if c.claim_id == "PF-016")
    doc = parse_form("x.pdf", (DOCS / "활동보고서_PF-016_합계다름.pdf").read_bytes())
    assert doc.total_krw == sum(l.claimed_krw for l in claim.lines) + 45000
    assert any(r.label == "식비" for r in doc.rows)
    assert any(i.kind == "total_mismatch" for i in detect_intake_issues(claim, doc.total_krw))


@pytest.mark.parametrize("pid", list(load_plans()))
def test_plan_pdf_roundtrip(pid):
    want = load_plans()[pid]
    doc = parse_form(f"활동계획서_{pid}.pdf", (DOCS / f"활동계획서_{pid}.pdf").read_bytes(), "plan")
    got = plan_from_dict(plan_dict(doc, pid))
    for f in ("conference_name", "country", "city", "event_start", "event_end", "depart", "return_",
              "student_name", "department", "purpose"):
        assert getattr(got, f) == getattr(want, f), f
    assert sum(r.amount_krw for r in got.budget) == sum(r.amount_krw for r in want.budget)
    assert {r.item for r in got.budget} == {r.item for r in want.budget}


def test_real_hwp_form_if_present():
    """로컬에만 있는 실제 양식(.gitignore)이 있으면 HWP 경로를 끝까지 돌려 본다. 내용은 확인하지 않는다."""
    p = Path(__file__).resolve().parents[1] / "data" / "forms" / "활동보고서.hwp"
    if not p.exists():
        pytest.skip("실제 양식 HWP 없음")
    doc = parse_form(p.name, p.read_bytes())
    assert doc.rows and doc.total_krw == sum(r.amount_krw for r in doc.rows)
    assert doc.header.start is not None and doc.header.domestic is not None
