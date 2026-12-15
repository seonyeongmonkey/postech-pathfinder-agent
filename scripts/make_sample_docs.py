"""합성 활동보고서·활동계획서 PDF 생성 (가상 학생, 실제 서류 아님).

Pathfinder 양식의 표지 표와 소요비용(소요예산) 표를 같은 구조로 그린다. parsers/forms.py 시험과 화면 데모에 쓴다.
    python scripts/make_sample_docs.py
글꼴: Windows 맑은 고딕(C:/Windows/Fonts/malgun.ttf). 생성된 PDF 는 data/samples/docs/ 에 커밋한다.
"""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from fpdf import FPDF  # noqa: E402

from pathfinder.parsers.plans import load_plans  # noqa: E402
from pathfinder.parsers.testset import load_testset  # noqa: E402

OUT = ROOT / "data" / "samples" / "docs"
FONT = Path("C:/Windows/Fonts/malgun.ttf")

# 테스트셋 '신청 항목' 칸 → 보고서 '5. 소요비용' 칸
REPORT_ROW = {"항공료": "항공료", "국내교통비": "현지교통비", "현지교통비": "현지교통비", "숙박비": "숙박비",
              "식비": "식비", "보험료": "여행자보험료", "참가비": "참가등록비"}
REPORT_LAYOUT = [("1", "교통비", None), ("", "가) 항공료", "항공료"), ("", "나) 현지교통비", "현지교통비"),
                 ("2", "숙식비", None), ("", "가) 숙박비", "숙박비"), ("", "나) 식비", "식비"),
                 ("3", "기타경비", None), ("", "가) 여행자보험료", "여행자보험료"), ("", "나) 참가등록비", "참가등록비"),
                 ("", "다) 기타", "기타")]
PLAN_LAYOUT = [("1", "교통비", None), ("", "가) 항공료", "항공료"), ("", "나) 교통비(국내)", "교통비(국내)"),
               ("2", "숙박비", "숙박비"),
               ("3", "기타경비", None), ("", "가) 여행자보험료", "여행자보험료"), ("", "나) 참가등록비", "참가등록비"),
               ("", "다) 기타", "기타")]

STUDENTS = {"PF-015": ("김하늘 (가상)", "산업경영공학과", 3), "PF-016": ("이바다 (가상)", "컴퓨터공학과", 2),
            "PF-025": ("박노을 (가상)", "기계공학과", 4), "FT-13": ("최들 (가상)", "산업경영공학과", 3)}


def new_pdf(title: str) -> FPDF:
    pdf = FPDF()
    pdf.add_font("malgun", fname=str(FONT))
    pdf.add_font("malgun", style="B", fname=str(FONT.with_name("malgunbd.ttf")))
    pdf.set_font("malgun", size=10)
    pdf.add_page()
    pdf.set_font("malgun", size=14)
    pdf.cell(0, 9, title, new_x="LMARGIN", new_y="NEXT", align="C")
    pdf.set_font("malgun", size=8)
    pdf.cell(0, 5, "※ 품질경영 텀프로젝트용 합성 문서입니다. 학생과 학회는 가상입니다.", new_x="LMARGIN", new_y="NEXT", align="C")
    pdf.ln(3)
    pdf.set_font("malgun", size=9)
    return pdf


def cover(pdf: FPDF, rows: list[tuple[str, ...]]) -> None:
    with pdf.table(col_widths=(30, 35, 45, 30, 50), text_align="LEFT", first_row_as_headings=False) as t:
        for r in rows:
            row = t.row()
            if len(r) == 2:
                row.cell(r[0])
                row.cell(r[1], colspan=4)
            else:
                for c in r:
                    row.cell(c)
    pdf.ln(4)


def cost_table(pdf: FPDF, heading: str, layout, amounts: dict, details: dict, total: int) -> None:
    pdf.set_font("malgun", size=11)
    pdf.cell(0, 7, heading, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("malgun", size=9)
    with pdf.table(col_widths=(14, 36, 80, 30, 30), text_align="LEFT") as t:
        head = t.row()
        for h in ("비목 번호", "구분 비목", "산출내역", "소요비용 (원)", "비고"):
            head.cell(h)
        for no, label, key in layout:
            row = t.row()
            row.cell(no)
            row.cell(label)
            row.cell(details.get(key, "") if key else "")
            row.cell(f"{amounts[key]:,}원" if key and key in amounts else "")
            row.cell("")
        row = t.row()
        row.cell("활동비 총액", colspan=3)
        row.cell(f"{total:,}원")
        row.cell("")


def report_pdf(claim, extra_rows: dict | None = None, suffix: str = "") -> Path:
    name, dept, year = STUDENTS.get(claim.claim_id, ("홍길동 (가상)", "산업경영공학과", 3))
    amounts: dict = defaultdict(int)
    details: dict = defaultdict(list)
    for ln in claim.lines:
        key = REPORT_ROW.get(ln.item, "기타")
        amounts[key] += ln.claimed_krw
        details[key].append(ln.detail)
    for key, (detail, amt) in (extra_rows or {}).items():
        amounts[key] += amt
        details[key].append(detail)
    details = {k: ", ".join(v) for k, v in details.items()}
    total = sum(amounts.values())
    period = f"{claim.event_start:%Y.%m.%d} ~ {claim.event_end:%Y.%m.%d}"
    pdf = new_pdf("2026학년도 2학기 Pathfinder제도 바우처 활동보고서")
    cover(pdf, [
        ("활동구분", "□ 국외   ■ 국내" if claim.domestic else "■ 국외   □ 국내"),
        ("활동내용 (행사명)", claim.title or claim.claim_id),
        ("활동기간", period),
        ("활동 국가/지역", "활동국가", claim.country, "활동지역", claim.city),
        ("신청자 인적사항", "성명", name, "학과", dept),
        ("", "학년/학기", f"{year}/{year * 2}", "학번", "(가상)"),
        ("소요비용", f"{total:,}원"),
    ])
    pdf.multi_cell(0, 5, "1. 활동개요\n가상의 학회에 참가해 연구를 발표했습니다. (합성 본문)")
    pdf.ln(3)
    cost_table(pdf, "5. 소요비용", REPORT_LAYOUT, amounts, details, total)
    out = OUT / f"활동보고서_{claim.claim_id}{suffix}.pdf"
    pdf.output(str(out))
    return out


def plan_pdf(plan) -> Path:
    amounts: dict = defaultdict(int)
    details: dict = defaultdict(list)
    for r in plan.budget:
        amounts[r.item] += r.amount_krw
        details[r.item].append(r.detail)
    details = {k: ", ".join(v) for k, v in details.items()}
    total = sum(amounts.values())
    domestic = plan.country in ("대한민국", "한국")
    pdf = new_pdf("2026학년도 2학기 Pathfinder제도 바우처 활동계획서")
    cover(pdf, [
        ("활동구분", "□ 국외   ■ 국내" if domestic else "■ 국외   □ 국내"),
        ("활동내용 (행사명)", plan.conference_name),
        ("활동기간", f"{plan.event_start:%Y.%m.%d} ~ {plan.event_end:%Y.%m.%d}"),
        ("활동 국가/지역", "활동국가", plan.country, "활동지역", plan.city),
        ("출국일", f"{plan.depart:%Y.%m.%d}"),
        ("귀국일", f"{plan.return_:%Y.%m.%d}"),
        ("신청자 인적사항", "성명", plan.student_name, "학과", plan.department),
        ("", "학년/학기", f"{plan.year or 3}/{(plan.year or 3) * 2}", "학번", "(가상)"),
        ("활동목적", plan.purpose),
        ("소요예산", f"{total:,}원"),
    ])
    cost_table(pdf, "7. 소요예산", PLAN_LAYOUT, amounts, details, total)
    out = OUT / f"활동계획서_{plan.plan_id}.pdf"
    pdf.output(str(out))
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ts = load_testset()
    by_id = {c.claim_id: c for c in ts.claims}
    made = [report_pdf(by_id[cid]) for cid in ("PF-015", "PF-016", "PF-025")]
    # 보고서에는 식비를 적었는데 영수증 파일에는 없는 경우: 접수 단계에서 합계 차이를 묻는다
    made.append(report_pdf(by_id["PF-016"], {"식비": ("현지 식사 (영수증 미첨부)", 45000)}, "_합계다름"))
    try:
        from eval.freetext_set import build_freetext_set
        ft = {c.claim_id: c for c in build_freetext_set(ts).claims}
        made.append(report_pdf(ft["FT-13"]))
    except Exception as e:  # noqa: BLE001
        print("FT-13 생략:", e)
    for p in load_plans().values():
        made.append(plan_pdf(p))
    for p in made:
        print(p.relative_to(ROOT))


if __name__ == "__main__":
    main()
