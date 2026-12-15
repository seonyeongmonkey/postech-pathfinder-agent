"""합성 영수증 이미지(JPG) 생성. 가게·학생은 모두 가상이고, 값은 테스트셋 신청항목 그대로다.

    python scripts/make_receipt_images.py
data/samples/receipts/{신청ID}/ 에 줄마다 JPG 하나와 정답(truth.json)을 만든다.
truth.json 은 영수증 이미지 읽기 정확도를 재는 데 쓴다(eval/receipt_read.py).
"""

from __future__ import annotations

import json
import random
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402

from pathfinder.parsers.testset import load_testset  # noqa: E402

OUT = ROOT / "data" / "samples" / "receipts"
FONT = "C:/Windows/Fonts/malgun.ttf"
BOLD = "C:/Windows/Fonts/malgunbd.ttf"
SYM = {"USD": "$", "JPY": "¥", "EUR": "€", "GBP": "£", "KRW": "₩"}

SHOP = {  # 칸·내역 → (가게 이름, 주소 줄) 모두 가상
    "참가비": ("Conference Registration Office", "Online payment"),
    "항공료": ("Hanbit Air (가상 항공사)", "e-Ticket Receipt"),
    "숙박비": ("Harborview Inn", "100 Example St."),
    "보험료": ("가상손해보험(주)", "여행자보험 영수증"),
    "국내교통비": ("한빛리무진(가상)", "승차권 영수증"),
    "식비": ("Corner Street Diner", "12 Sample Ave."),
    "현지교통비": ("City Taxi Co.", "Trip receipt"),
}


def money(cur: str, amt: Decimal) -> str:
    if cur in ("JPY", "KRW"):
        s = f"{int(amt):,}"
        return f"{s}원" if cur == "KRW" else f"¥{s}"
    return f"{SYM.get(cur, cur + ' ')}{amt:,.2f}"


def draw_receipt(line, rng: random.Random) -> Image.Image:
    korean = line.currency == "KRW"
    shop, addr = SHOP.get(line.item, ("Example Store", "Receipt"))
    if "렌터카" in line.detail:
        shop, addr = "제주가상렌터카", "차량 대여 영수증"
    W = 620
    lines: list[tuple[str, int, bool]] = [(shop, 26, True), (addr, 17, False), ("-" * 44, 17, False)]
    date_s = f"{line.pay_date:%Y-%m-%d}" if rng.random() < 0.5 else f"{line.pay_date:%m/%d/%Y}" if not korean \
        else f"{line.pay_date:%Y.%m.%d}"
    lines.append((("거래일시  " if korean else "Date: ") + date_s, 18, False))
    lines.append((("영수증번호  " if korean else "Receipt No: ") + line.receipt_no, 18, False))
    if line.check_in and line.check_out:
        lines.append((f"Check-in: {line.check_in:%Y-%m-%d}   Check-out: {line.check_out:%Y-%m-%d}", 17, False))
    lines.append(("-" * 44, 17, False))
    lines.append((line.detail, 19, False))
    if not korean and line.item == "식비":
        sub = (line.amount_foreign / Decimal("1.18")).quantize(Decimal("0.01"))
        lines.append((f"Subtotal {money(line.currency, sub)}", 17, False))
        lines.append((f"Tax/Tip {money(line.currency, line.amount_foreign - sub)}", 17, False))
    lines.append(("-" * 44, 17, False))
    lines.append(((f"합계  {money('KRW', line.amount_foreign)}") if korean
                  else f"TOTAL ({line.currency})  {money(line.currency, line.amount_foreign)}", 24, True))
    lines.append(("카드 승인 완료" if korean else "PAID - CARD", 16, False))
    H = 60 + sum(s + 14 for _, s, _ in lines)
    im = Image.new("RGB", (W, H), (252, 251, 247))
    d = ImageDraw.Draw(im)
    y = 30
    for text, size, bold in lines:
        f = ImageFont.truetype(BOLD if bold else FONT, size)
        w = d.textlength(text, font=f)
        x = (W - w) / 2 if bold or text.startswith("-") else 36
        d.text((x, y), text, fill=(30, 30, 30), font=f)
        y += size + 14
    # 휴대폰 사진처럼: 약간 기울이고 흐리게
    im = im.rotate(rng.uniform(-2.5, 2.5), expand=True, fillcolor=(210, 210, 205))
    if rng.random() < 0.5:
        im = im.filter(ImageFilter.GaussianBlur(0.6))
    return im


def main(claim_ids=("PF-015", "PF-016", "PF-025", "FT-13")) -> None:
    ts = load_testset()
    claims = {c.claim_id: c for c in ts.claims}
    try:
        from eval.freetext_set import build_freetext_set
        claims.update({c.claim_id: c for c in build_freetext_set(ts).claims})
    except Exception:  # noqa: BLE001
        pass
    rng = random.Random(7)
    for cid in claim_ids:
        c = claims[cid]
        folder = OUT / cid
        folder.mkdir(parents=True, exist_ok=True)
        truth = {}
        for ln in c.lines:
            name = f"영수증_{cid}_{ln.line_no}.jpg"
            draw_receipt(ln, rng).save(folder / name, "JPEG", quality=85)
            truth[name] = {"line_no": ln.line_no, "item": ln.item, "detail": ln.detail,
                           "pay_date": str(ln.pay_date), "currency": ln.currency,
                           "amount": str(ln.amount_foreign), "receipt_no": ln.receipt_no,
                           "check_in": str(ln.check_in) if ln.check_in else None,
                           "check_out": str(ln.check_out) if ln.check_out else None,
                           "claimed_krw": ln.claimed_krw}
        (folder / "truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8")
        print(folder.relative_to(ROOT), len(truth))


if __name__ == "__main__":
    main()
