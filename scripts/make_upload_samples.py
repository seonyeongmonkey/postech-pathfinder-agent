"""담당자 화면 시연용 업로드 파일 (data/samples/uploads/). 합성 테스트셋과 자유 서술 세트에서 만든다.

    python scripts/make_upload_samples.py
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval.freetext_set import build_freetext_set  # noqa: E402
from pathfinder.parsers.receipts import LINE_COLUMNS, claim_to_rows, write_upload_xlsx  # noqa: E402
from pathfinder.parsers.testset import load_testset  # noqa: E402

OUT = ROOT / "data" / "samples" / "uploads"
SAMPLES = {
    "정산_PF-015_결함없음.xlsx": ["PF-015"],
    "정산_PF-016_개인일정숙박.xlsx": ["PF-016"],
    "정산_PF-085_2인1실.xlsx": ["PF-085"],
    "정산_FT-13_보험료칸_렌터카.xlsx": ["FT-13"],
    "정산_FT-09_항공사명만.xlsx": ["FT-09"],
    "정산_묶음_5건.xlsx": ["PF-015", "PF-016", "PF-025", "FT-13", "FT-09"],
}
RECEIPTS_ONLY = {"영수증만_PF-025.csv": "PF-025"}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ts = load_testset()
    claims = {c.claim_id: c for c in ts.claims} | {c.claim_id: c for c in build_freetext_set(ts).claims}
    for name, ids in SAMPLES.items():
        write_upload_xlsx([claims[i] for i in ids], OUT / name)
    for name, cid in RECEIPTS_ONLY.items():
        _, rows = claim_to_rows(claims[cid])
        with open(OUT / name, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=LINE_COLUMNS)
            w.writeheader()
            for r in rows:
                w.writerow({k: ("" if v is None else v) for k, v in r.items()})
    print(f"{len(SAMPLES) + len(RECEIPTS_ONLY)}개 파일: {OUT}")


if __name__ == "__main__":
    main()
