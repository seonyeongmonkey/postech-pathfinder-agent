"""lec04_02 도구 패턴의 입력 층: 활동계획서·활동보고서 HWP(hwp5html)/PDF(pdfplumber) 표 추출.

양식(Pathfinder 바우처)의 두 표를 읽는다.
- 표지 표: 활동구분(국외/국내 체크), 활동내용(행사명), 활동기간, 활동국가·지역, 신청자 인적사항, 소요비용
- 소요비용(보고서 '5. 소요비용') / 소요예산(계획서 '7. 소요예산') 표: 비목 번호 | 구분 비목 | 산출내역 | 소요비용 | 비고

숫자(금액, 날짜)는 정규식으로 읽고 LLM 을 쓰지 않는다. 묶음 머리 줄('1 교통비', '2 숙식비')은 금액이 없으면 건너뛴다.
읽지 못한 칸은 warnings 에 남기고, 화면에서 담당자가 고쳐 넣는다.
"""

from __future__ import annotations

import io
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from pydantic import BaseModel

Table = list[list[str]]
CHECKED = ("", "■", "☑", "▣", "☒", "✔", "✓", "√", "V", "v")

# 양식 칸 이름 → 정규화한 칸 이름 (정산 항목 분류는 판정 에이전트가 내역으로 다시 한다)
REPORT_ITEM = {
    "항공료": "항공료", "현지교통비": "현지교통비", "국내교통비": "국내교통비", "교통비(국내)": "국내교통비",
    "숙박비": "숙박비", "식비": "식비", "여행자보험료": "보험료", "보험료": "보험료",
    "참가등록비": "참가비", "참가비": "참가비", "등록비": "참가비", "기타": "기타",
}
PLAN_ITEM = {  # 계획서 '7. 소요예산' 칸 (plan_checks 가 쓰는 이름)
    "항공료": "항공료", "교통비(국내)": "교통비(국내)", "국내교통비": "교통비(국내)", "현지교통비": "교통비(국내)",
    "숙박비": "숙박비", "여행자보험료": "여행자보험료", "보험료": "여행자보험료",
    "참가등록비": "참가등록비", "참가비": "참가등록비", "등록비": "참가등록비", "기타": "기타", "식비": "기타",
}
GROUP_HEADS = {"교통비", "숙식비", "기타경비", "체재비"}


class CostRow(BaseModel):
    row_no: int
    label: str            # 양식 칸 이름 그대로 (예: '나) 현지교통비' → '현지교통비')
    detail: str
    amount_krw: int
    note: str = ""


class FormHeader(BaseModel):
    domestic: bool | None = None
    title: str | None = None
    start: date | None = None
    end: date | None = None
    country: str | None = None
    city: str | None = None
    organizer: str | None = None
    student_name: str | None = None
    department: str | None = None
    year: int | None = None
    depart: date | None = None
    return_: date | None = None
    purpose: str | None = None
    total_krw: int | None = None


class FormDoc(BaseModel):
    kind: str                      # report | plan
    header: FormHeader
    rows: list[CostRow]
    total_krw: int | None          # 표의 총액 줄 (없으면 줄 합계)
    warnings: list[str] = []


@dataclass
class RawDoc:
    tables: list[Table] = field(default_factory=list)
    text: str = ""


# ── 읽기 ────────────────────────────────────────────────────
def _norm(s: str) -> str:
    return " ".join(str(s or "").replace("\r", "\n").split())


def read_xhtml_tables(xhtml: bytes | str) -> RawDoc:
    from lxml import etree

    root = etree.fromstring(xhtml.encode("utf-8") if isinstance(xhtml, str) else xhtml)
    tables: list[Table] = []
    for tb in root.iter("{*}table"):
        rows = []
        for tr in tb.iter("{*}tr"):
            cells = ["".join(td.itertext()) for td in tr if etree.QName(td).localname in ("td", "th")]
            if cells:
                rows.append(cells)
        tables.append(rows)
    text = "\n".join(t for t in root.itertext())
    return RawDoc(tables, text)


def read_hwp(data: bytes) -> RawDoc:
    """pyhwp 의 hwp5html 로 xhtml 을 만든 뒤 표를 읽는다."""
    with tempfile.TemporaryDirectory() as d:
        src, out = Path(d) / "in.hwp", Path(d) / "out"
        src.write_bytes(data)
        cmd = [sys.executable, "-c", "import sys; from hwp5.hwp5html import main; sys.exit(main())",
               "--output", str(out), str(src)]
        r = subprocess.run(cmd, capture_output=True, timeout=120)
        page = out / "index.xhtml"
        if not page.exists():
            raise ValueError(f"HWP 파일을 읽지 못했습니다: {r.stderr.decode('utf-8', 'ignore')[-300:]}")
        return read_xhtml_tables(page.read_bytes())


def read_pdf(data: bytes) -> RawDoc:
    import pdfplumber

    doc = RawDoc()
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            for t in page.extract_tables():
                doc.tables.append([[c or "" for c in row] for row in t])
            doc.text += (page.extract_text() or "") + "\n"
    return doc


def read_doc(name: str, data: bytes) -> RawDoc:
    ext = Path(name).suffix.lower()
    if ext == ".hwp":
        return read_hwp(data)
    if ext == ".pdf":
        return read_pdf(data)
    if ext in (".xhtml", ".html", ".htm"):
        return read_xhtml_tables(data)
    raise ValueError(f"지원하지 않는 파일 형식입니다: {ext} (PDF, HWP 만 받습니다)")


# ── 값 해석 ─────────────────────────────────────────────────
_DATE = re.compile(r"(20\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})")


def parse_dates(s: str) -> list[date]:
    out = []
    for y, m, d in _DATE.findall(s or ""):
        try:
            out.append(date(int(y), int(m), int(d)))
        except ValueError:
            pass
    return out


def parse_won(s: str) -> int | None:
    t = _norm(s).replace(",", "").replace("원", "").replace(" ", "")
    m = re.search(r"-?\d+", t)
    return int(m.group()) if m else None


def checked_option(cell: str, options: tuple[str, ...]) -> str | None:
    """'□ 국외  국내' → '국내'. 선택지 바로 앞 기호가 체크 기호인 것을 고른다."""
    s = cell.replace("\r", " ")
    for opt in options:
        i = s.find(opt)
        if i < 0:
            continue
        before = s[:i].rstrip()
        if before and before[-1] in CHECKED:
            return opt
    return None


def _label(cell: str) -> str:
    s = _norm(cell)
    s = re.sub(r"^(\d+\s*)?([가-하]\)\s*)?", "", s)
    return s.replace(" ", "")


def _kv(tables: list[Table]) -> list[tuple[str, str]]:
    """표의 (칸 이름, 오른쪽 값) 쌍. 같은 줄에 이름-값이 여러 번 있으면 모두."""
    pairs = []
    for t in tables:
        for row in t:
            cells = [c for c in row]
            for i, c in enumerate(cells[:-1]):
                k = _norm(c).replace(" ", "")
                if not k or len(k) > 20:
                    continue
                v = next((x for x in cells[i + 1:] if _norm(x)), "")
                pairs.append((k, v))
    return pairs


def parse_header(raw: RawDoc) -> tuple[FormHeader, list[str]]:
    h, warn = FormHeader(), []
    pairs = _kv(raw.tables)

    def first(*keys: str) -> str | None:
        for exact in (True, False):  # 같은 이름이 먼저, 그다음 앞부분이 같은 이름
            for k, v in pairs:
                hit = k in keys if exact else any(k.startswith(x) for x in keys)
                if hit and _norm(v):
                    return v
        return None

    if (v := first("활동구분")) is not None:
        opt = checked_option(v, ("국외", "국내"))
        h.domestic = None if opt is None else (opt == "국내")
    if (v := first("활동내용(행사명)", "행사명", "학회명", "활동명")):
        h.title = _norm(v)
    if (v := first("활동기간", "학회기간", "행사기간")):
        ds = parse_dates(v)
        if ds:
            h.start, h.end = ds[0], ds[-1] if len(ds) > 1 else ds[0]
    if (v := first("활동국가", "국가")):
        h.country = _norm(v)
    if (v := first("활동지역", "도시", "지역")):
        h.city = _norm(v)
    if (v := first("주최/주관기관", "주최")):
        h.organizer = _norm(v)
    if (v := first("성명")):
        h.student_name = _norm(v)
    if (v := first("학과")):
        h.department = _norm(v)
    if (v := first("학년/학기", "학년")):
        m = re.search(r"\d", v)
        h.year = int(m.group()) if m else None
    if (v := first("출국일", "출발일", "출국")):
        ds = parse_dates(v)
        h.depart = ds[0] if ds else None
    if (v := first("귀국일", "복귀일", "귀국")):
        ds = parse_dates(v)
        h.return_ = ds[0] if ds else None
    if (v := first("활동목적", "목적")):
        h.purpose = _norm(v)
    if (v := first("소요비용", "소요예산", "총소요")):
        h.total_krw = parse_won(v)
    # 본문에 '출국 ... 귀국' 일정이 글로만 있는 경우
    if h.depart is None or h.return_ is None:
        m = re.search(r"출국[^\n]{0,30}?(20\d{2}[^\n]{0,15})", raw.text)
        n = re.search(r"귀국[^\n]{0,30}?(20\d{2}[^\n]{0,15})", raw.text)
        if m and h.depart is None and parse_dates(m.group(1)):
            h.depart = parse_dates(m.group(1))[0]
        if n and h.return_ is None and parse_dates(n.group(1)):
            h.return_ = parse_dates(n.group(1))[0]

    for f, name in (("domestic", "활동구분(국외/국내)"), ("title", "행사명"), ("start", "활동기간"),
                    ("country", "활동국가"), ("city", "활동지역")):
        if getattr(h, f) is None:
            warn.append(f"표지에서 {name}을 읽지 못했습니다.")
    return h, warn


def _cost_table(raw: RawDoc) -> Table | None:
    for t in raw.tables:
        for row in t[:3]:
            j = _norm(" ".join(row)).replace(" ", "")
            if "산출내역" in j or ("비목" in j and "소요" in j):
                return t
    return None


def parse_cost_rows(raw: RawDoc) -> tuple[list[CostRow], int | None, list[str]]:
    t = _cost_table(raw)
    if t is None:
        return [], None, ["소요비용(소요예산) 표를 찾지 못했습니다."]
    # 머리 줄에서 열 위치를 찾는다
    head_i, cols = 0, {}
    for i, row in enumerate(t[:3]):
        names = [_norm(c).replace(" ", "") for c in row]
        if any("산출내역" in n for n in names):
            head_i = i
            for j, n in enumerate(names):
                if "산출내역" in n:
                    cols["detail"] = j
                elif "소요" in n or "금액" in n:
                    cols["amount"] = j
                elif "비고" in n:
                    cols["note"] = j
                elif "비목" in n and "번호" not in n:
                    cols["label"] = j
            break
    rows, total, warn = [], None, []
    for row in t[head_i + 1:]:
        cells = [_norm(c) for c in row]
        if not any(cells):
            continue
        joined = "".join(cells).replace(" ", "")
        amt_cell = cells[cols["amount"]] if "amount" in cols and cols["amount"] < len(cells) else ""
        if any(x in joined for x in ("총액", "합계", "총계")):
            total = parse_won(amt_cell) or parse_won(cells[-1]) or total
            continue
        if "label" in cols and cols["label"] < len(cells) and cells[cols["label"]]:
            label = _label(cells[cols["label"]])
        else:  # 비목 칸이 합쳐져 있으면 처음 나오는 글자 칸
            label = next((_label(c) for c in cells if _label(c) and not _label(c).isdigit()), "")
        detail = cells[cols["detail"]] if "detail" in cols and cols["detail"] < len(cells) else ""
        note = cells[cols["note"]] if "note" in cols and cols["note"] < len(cells) else ""
        amount = parse_won(amt_cell) if amt_cell else None
        if amount is None:
            if detail and label not in GROUP_HEADS:
                warn.append(f"'{label}' 줄의 금액을 읽지 못했습니다.")
            continue
        rows.append(CostRow(row_no=len(rows) + 1, label=label, detail=detail, amount_krw=amount, note=note))
    if total is None and rows:
        total = sum(r.amount_krw for r in rows)
    return rows, total, warn


def parse_form(name: str, data: bytes, kind: str = "report") -> FormDoc:
    raw = read_doc(name, data)
    header, w1 = parse_header(raw)
    rows, total, w2 = parse_cost_rows(raw)
    if total is None:
        total = header.total_krw
    return FormDoc(kind=kind, header=header, rows=rows, total_krw=total, warnings=w1 + w2)


# ── 도메인으로 옮기기 ────────────────────────────────────────
def report_item(label: str) -> str:
    return REPORT_ITEM.get(label, "기타")


def plan_item(label: str) -> str:
    return PLAN_ITEM.get(label, "기타")


def report_claim_head(doc: FormDoc, claim_id: str) -> dict:
    """보고서 표지 → 정산 접수 화면의 신청건 정보(CLAIM_COLUMNS 이름)."""
    h = doc.header
    return {
        "신청ID": claim_id,
        "활동구분": None if h.domestic is None else ("국내" if h.domestic else "해외"),
        "국가": h.country, "도시": h.city,
        "학회 시작일": h.start, "학회 종료일": h.end,
        "출발일": h.depart or h.start, "복귀일": h.return_ or h.end,
        "활동명(가상)": h.title, "일정 변경": "N", "사유서 첨부": "-",
    }


def plan_dict(doc: FormDoc, plan_id: str) -> dict:
    """계획서 → plan_from_dict 입력. 빠진 값은 빈 값으로 두고 화면에서 채운다."""
    h = doc.header
    budget = []
    for r in doc.rows:
        item = plan_item(r.label)
        detail = r.detail if item != "기타" or r.label == "기타" else f"{r.label}: {r.detail}".strip(": ")
        budget.append({"item": item, "detail": detail, "amount_krw": r.amount_krw})
    return {
        "plan_id": plan_id, "claim_id": None,
        "student_name": h.student_name or "", "department": h.department or "", "year": h.year,
        "activity_type": "학회", "title": h.title or "", "conference_name": h.title or "",
        "country": h.country or "", "city": h.city or "",
        "event_start": h.start, "event_end": h.end,
        "depart": h.depart or h.start, "return": h.return_ or h.end,
        "purpose": h.purpose or "", "budget": budget,
    }
