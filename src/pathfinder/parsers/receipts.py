"""정산 신청 업로드 파서: xlsx/csv (테스트셋 '신청건'·'신청항목'과 같은 열).

- xlsx 에 '신청건'과 '신청항목' 시트가 둘 다 있으면 여러 신청건을 한 번에 읽는다.
- 시트 하나(또는 csv)면 '신청항목' 열만 있는 영수증 파일로 보고, 신청건 정보(학회 기간 등)는 따로 받는다.
PDF 영수증(LLM 필드 추출)은 이후 단계에서 붙인다.
"""

from __future__ import annotations

import csv
import io
from typing import Any, BinaryIO

import openpyxl

from pathfinder.domain.models import Claim, LineItem
from pathfinder.parsers.testset import claim_from_row, line_from_row

LINE_COLUMNS = ["신청ID", "항목번호", "영수증번호", "신청 항목", "내역", "결제일", "통화", "결제 금액(결제 통화)",
                "신청 원화금액(원)", "증빙 첨부", "체크인", "체크아웃", "비고"]
CLAIM_COLUMNS = ["신청ID", "활동구분", "활동명(가상)", "국가", "도시", "학회 시작일", "학회 종료일", "출발일", "복귀일",
                 "활동 유형", "일정 변경", "사유서 첨부"]


def _sheet_rows(ws) -> list[dict[str, Any]]:
    it = ws.iter_rows(values_only=True)
    header = [str(h).strip() if h is not None else "" for h in next(it)]
    return [dict(zip(header, r)) for r in it if r and r[0] not in (None, "")]


def _missing(rows: list[dict], cols: list[str], optional: set[str]) -> list[str]:
    have = set(rows[0]) if rows else set()
    return [c for c in cols if c not in have and c not in optional]


def read_upload(name: str, data: bytes | BinaryIO) -> tuple[list[dict], list[dict]]:
    """(신청건 행, 신청항목 행). 신청건 시트가 없으면 앞쪽은 빈 목록."""
    raw = data if isinstance(data, bytes) else data.read()
    if name.lower().endswith(".csv"):
        text = raw.decode("utf-8-sig")
        lines = [r for r in csv.DictReader(io.StringIO(text)) if any(v for v in r.values())]
        return [], [{k: (v if v != "" else None) for k, v in r.items()} for r in lines]
    wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
    if "신청항목" in wb.sheetnames:
        lines = _sheet_rows(wb["신청항목"])
        claims = _sheet_rows(wb["신청건"]) if "신청건" in wb.sheetnames else []
        return claims, lines
    return [], _sheet_rows(wb.worksheets[0])


def claims_from_upload(name: str, data: bytes | BinaryIO, header: dict | None = None) -> list[Claim]:
    """업로드 파일 → Claim 목록. 신청건 시트가 없으면 header(신청건 열 이름의 dict)로 한 건을 만든다."""
    claim_rows, line_rows = read_upload(name, data)
    if not line_rows:
        raise ValueError("영수증(신청항목) 행이 없습니다.")
    miss = _missing(line_rows, LINE_COLUMNS, {"신청ID", "체크인", "체크아웃", "비고"})
    if miss:
        raise ValueError(f"영수증 파일에 열이 없습니다: {', '.join(miss)}")
    if not claim_rows:
        if not header:
            raise ValueError("신청건 정보(학회 기간 등)가 필요합니다.")
        claim_rows = [header]
        for r in line_rows:
            r["신청ID"] = header["신청ID"]
    miss = _missing(claim_rows, CLAIM_COLUMNS, {"활동명(가상)", "활동 유형", "사유서 첨부"})
    if miss:
        raise ValueError(f"신청건 정보에 열이 없습니다: {', '.join(miss)}")
    by_claim: dict[str, list[LineItem]] = {}
    for r in line_rows:
        li = line_from_row(r)
        by_claim.setdefault(li.claim_id, []).append(li)
    out = []
    for r in claim_rows:
        c = claim_from_row(r, sorted(by_claim.get(str(r["신청ID"]).strip(), []), key=lambda l: l.line_no))
        if not c.lines:
            raise ValueError(f"{c.claim_id}: 영수증 행이 없습니다.")
        out.append(c)
    return out


def claim_to_rows(claim: Claim) -> tuple[dict, list[dict]]:
    """Claim → (신청건 행, 신청항목 행). 업로드 예시 파일과 재제출 편집에 쓴다."""
    yn = lambda b: "Y" if b else "N"  # noqa: E731
    head = {
        "신청ID": claim.claim_id, "활동구분": "국내" if claim.domestic else "해외", "활동명(가상)": claim.title,
        "국가": claim.country, "도시": claim.city, "학회 시작일": claim.event_start, "학회 종료일": claim.event_end,
        "출발일": claim.depart, "복귀일": claim.return_, "활동 유형": claim.activity_type,
        "일정 변경": yn(claim.schedule_changed),
        "사유서 첨부": "-" if claim.reason_doc is None else yn(claim.reason_doc),
    }
    lines = [{
        "신청ID": l.claim_id, "항목번호": l.line_no, "영수증번호": l.receipt_no, "신청 항목": l.item, "내역": l.detail,
        "결제일": l.pay_date, "통화": l.currency, "결제 금액(결제 통화)": float(l.amount_foreign),
        "신청 원화금액(원)": l.claimed_krw, "증빙 첨부": yn(l.has_evidence), "체크인": l.check_in,
        "체크아웃": l.check_out, "비고": l.note,
    } for l in claim.lines]
    return head, lines


def write_upload_xlsx(claims: list[Claim], path) -> None:
    wb = openpyxl.Workbook()
    ws_c = wb.active
    ws_c.title = "신청건"
    ws_l = wb.create_sheet("신청항목")
    ws_c.append(CLAIM_COLUMNS)
    ws_l.append(LINE_COLUMNS)
    for c in claims:
        head, lines = claim_to_rows(c)
        ws_c.append([head[k] for k in CLAIM_COLUMNS])
        for r in lines:
            ws_l.append([r[k] for k in LINE_COLUMNS])
    for ws in (ws_c, ws_l):
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = max(10, min(40, max(len(str(c.value or "")) for c in col) + 2))
    wb.save(path)
