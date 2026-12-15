"""영수증 이미지 읽기 정확도. data/samples/receipts/*/truth.json 과 비교한다.

    python -m eval.receipt_read
필드별 일치율(결제일, 통화, 금액, 영수증 번호, 체크인·아웃)과 원화 일치율(코드 환산 결과 = 신청 원화)을 낸다.
결과는 eval/reports/receipt_read_*.md 에 남긴다.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from pathfinder.parsers.receipt_images import parse_amount, parse_iso, read_receipts, to_line_row
from pathfinder.parsers.testset import load_testset

ROOT = Path(__file__).resolve().parents[1]
RECEIPTS = ROOT / "data" / "samples" / "receipts"
REPORTS = ROOT / "eval" / "reports"


def main() -> None:
    fx = load_testset().fx
    files, truths = [], []
    for t in sorted(RECEIPTS.glob("*/truth.json")):
        for name, tr in json.loads(t.read_text(encoding="utf-8")).items():
            files.append((name, (t.parent / name).read_bytes()))
            truths.append(tr)
    t0 = datetime.now()
    got = asyncio.run(read_receipts(files))
    secs = (datetime.now() - t0).total_seconds()
    fields = ["pay_date", "currency", "amount", "receipt_no", "check_in", "check_out", "krw"]
    hit = {f: 0 for f in fields}
    rows = []
    for (name, _), tr, g in zip(files, truths, got):
        if isinstance(g, Exception):
            rows.append(f"- {name}: 실패 ({g})")
            continue
        row, _ = to_line_row(g, "X", tr["line_no"], fx, name)
        ok = {
            "pay_date": str(parse_iso(g.pay_date)) == tr["pay_date"],
            "currency": (g.currency or "").upper() == tr["currency"],
            "amount": parse_amount(g.amount) == Decimal(tr["amount"]),
            "receipt_no": (g.receipt_no or "").replace(" ", "") == tr["receipt_no"],
            "check_in": (str(parse_iso(g.check_in)) if g.check_in else None) == tr["check_in"],
            "check_out": (str(parse_iso(g.check_out)) if g.check_out else None) == tr["check_out"],
            "krw": row["신청 원화금액(원)"] == tr["claimed_krw"],
        }
        for f in fields:
            hit[f] += ok[f]
        bad = [f for f in fields if not ok[f]]
        rows.append(f"- {name}: 칸 추정 {g.suggested_item} (신청 칸 {tr['item']}), "
                    + ("모두 일치" if not bad else "불일치 " + ", ".join(
                        f"{f}(읽음 {getattr(g, f, row['신청 원화금액(원)']) if f != 'krw' else row['신청 원화금액(원)']} / "
                        f"정답 {tr[f] if f != 'krw' else tr['claimed_krw']})" for f in bad)))
    n = len(files)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    md = [f"# 영수증 이미지 읽기 정확도 ({stamp})", "",
          f"합성 영수증 {n}장 (data/samples/receipts), 모델 gpt-4o-mini, 전체 {secs:.1f}초 (병렬)", ""]
    md += [f"- {f}: {hit[f]}/{n} ({hit[f] / n:.0%})" for f in fields]
    md += ["", "## 장별", ""] + rows
    REPORTS.mkdir(exist_ok=True)
    out = REPORTS / f"receipt_read_{stamp}.md"
    out.write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
