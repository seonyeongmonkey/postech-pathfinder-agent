"""영수증 이미지(JPG/PNG) → 신청항목 행. LLM(비전)은 영수증에 적힌 글자를 옮겨 적기만 한다.

- LLM: 가게 이름, 무엇을 샀는지, 결제일, 통화, 총액, 영수증 번호, 체크인·아웃을 영수증 문구 그대로 읽는다.
  계산하지 않고, 보이지 않으면 null 로 둔다. 학생이 고를 법한 칸(신청 항목)을 하나 추정한다.
- 코드: 날짜·금액 문자열 해석, 원화 환산(결제일 환율, tools/fx), 행 만들기.
읽은 값은 화면에서 담당자·학생이 확인하고 고친다(추출 오류 대비).
"""

from __future__ import annotations

import asyncio
import base64
import io
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from pathfinder.parsers.forms import parse_dates

ITEMS = ("참가비", "항공료", "숙박비", "보험료", "국내교통비", "식비", "현지교통비", "비자수수료", "기타")
MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}

PROMPT = """당신은 영수증 글자를 옮겨 적는 도우미입니다. 이미지에 보이는 값만 적고, 계산하거나 추측하지 않습니다.
- merchant: 가게·회사 이름
- detail: 무엇에 대한 결제인지 한 줄 (영수증 문구를 살려 짧게, 예: 'Hotel 3 nights', '학회 등록비', 'Lunch')
- pay_date: 결제일(거래일) YYYY-MM-DD. 숙박은 체크아웃·청구일이 아니라 결제일이 따로 있으면 그것.
- currency: 통화 ISO 코드(USD, JPY, EUR, KRW 등). '원', '₩'은 KRW, '¥'·'円'은 JPY.
- amount: 최종 결제 총액을 영수증에 적힌 숫자 그대로(쉼표 포함 가능). 세금·팁 포함 총액(TOTAL).
- receipt_no: 영수증·승인·주문·예약 번호 중 하나 (없으면 null)
- check_in, check_out: 숙박 영수증이면 YYYY-MM-DD, 아니면 null
- suggested_item: 이 영수증이 정산 항목 중 무엇에 가까운지 하나
  (참가비, 항공료, 숙박비, 보험료, 국내교통비, 식비, 현지교통비, 비자수수료, 기타)
- readable: 영수증으로 읽을 수 있으면 true, 영수증이 아니거나 거의 안 보이면 false
- note: 읽기 어려웠던 점 (없으면 빈 문자열)"""


class ReceiptFields(BaseModel):
    readable: bool
    merchant: str | None
    detail: str
    pay_date: str | None
    currency: str | None
    amount: str | None
    receipt_no: str | None
    check_in: str | None
    check_out: str | None
    suggested_item: Literal["참가비", "항공료", "숙박비", "보험료", "국내교통비", "식비", "현지교통비", "비자수수료", "기타"]
    note: str


def _image_url(name: str, data: bytes, max_side: int = 1600) -> str:
    mime = MIME.get(Path(name).suffix.lower(), "image/jpeg")
    try:  # 큰 사진은 줄여서 보낸다 (토큰 절약)
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        if max(im.size) > max_side:
            im.thumbnail((max_side, max_side))
            buf = io.BytesIO()
            im.convert("RGB").save(buf, "JPEG", quality=88)
            data, mime = buf.getvalue(), "image/jpeg"
    except Exception:  # noqa: BLE001
        pass
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


async def read_receipt(name: str, data: bytes, model: str | None = None) -> ReceiptFields:
    from pathfinder.llm.model_selector import ModelSelector, TaskType
    from pathfinder.llm.router import get_router

    model = model or ModelSelector().select(TaskType.EXTRACTION).model
    messages = [
        {"role": "system", "content": PROMPT},
        {"role": "user", "content": [
            {"type": "text", "text": f"파일 이름: {name}. 이 영수증의 값을 옮겨 적어 주세요."},
            {"type": "image_url", "image_url": {"url": _image_url(name, data), "detail": "high"}},
        ]},
    ]
    return await get_router().acompletion_with_response_model(ReceiptFields, model=model, messages=messages,
                                                               temperature=0)


async def read_receipts(files: list[tuple[str, bytes]], model: str | None = None) -> list[ReceiptFields | Exception]:
    return await asyncio.gather(*(read_receipt(n, d, model) for n, d in files), return_exceptions=True)


# ── 코드: 문자열 → 값, 원화 환산 ──────────────────────────────
def parse_iso(s: str | None) -> date | None:
    if not s:
        return None
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s.strip())
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return None
    ds = parse_dates(s)
    return ds[0] if ds else None


def parse_amount(s: str | None) -> Decimal | None:
    if not s:
        return None
    t = re.sub(r"[^\d.,\-]", "", s)
    if t.count(",") and t.count("."):          # 1,234.50
        t = t.replace(",", "")
    elif t.count(",") == 1 and len(t.split(",")[1]) == 2:   # 31,75 (유럽식 소수점)
        t = t.replace(",", ".")
    else:
        t = t.replace(",", "")
    try:
        return Decimal(t) if t not in ("", "-", ".") else None
    except InvalidOperation:
        return None


def to_line_row(f: ReceiptFields, claim_id: str, line_no: int, fx=None, file_name: str = "") -> tuple[dict, list[str]]:
    """읽은 값 → LINE_COLUMNS 행. 원화는 코드가 결제일 환율로 환산한다(fx 가 없거나 환율이 없으면 빈칸)."""
    warn = []
    pay = parse_iso(f.pay_date)
    cur = (f.currency or "").upper().strip() or None
    amt = parse_amount(f.amount)
    krw = None
    if amt is not None and cur == "KRW":
        krw = int(amt)
    elif amt is not None and cur and pay and fx is not None:
        try:
            r = fx.to_krw(cur, amt, pay)
            krw = r.krw if getattr(r, "krw", None) is not None else None
        except Exception:  # noqa: BLE001
            krw = None
    if not f.readable:
        warn.append(f"{file_name}: 영수증으로 읽지 못했습니다.")
    for v, name in ((pay, "결제일"), (cur, "통화"), (amt, "금액")):
        if v is None:
            warn.append(f"{file_name}: {name}을 읽지 못했습니다.")
    if amt is not None and cur and cur != "KRW" and krw is None:
        warn.append(f"{file_name}: {cur} {amt} 의 결제일 환율이 없어 원화를 비워 두었습니다.")
    detail = f.detail or (f.merchant or "")
    if f.merchant and f.merchant not in detail:
        detail = f"{detail} ({f.merchant})"
    row = {
        "신청ID": claim_id, "항목번호": line_no,
        "영수증번호": f.receipt_no or f"{claim_id}-IMG{line_no}",
        "신청 항목": f.suggested_item, "내역": detail,
        "결제일": pay, "통화": cur or "KRW",
        "결제 금액(결제 통화)": float(amt) if amt is not None else None,
        "신청 원화금액(원)": krw, "증빙 첨부": "Y",
        "체크인": parse_iso(f.check_in), "체크아웃": parse_iso(f.check_out),
        "비고": f"영수증 이미지에서 읽음: {file_name}" + (f" · {f.note}" if f.note else ""),
    }
    return row, warn
