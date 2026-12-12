"""테스트셋 로더: 100건 xlsx → Claim 목록 + 환율표 + 정답.

정답 시트는 수식이므로 openpyxl(data_only=True)로 Excel이 저장한 계산값을 읽는다.
에이전트 입력은 신청건·신청항목 시트뿐이다. 환율표는 환율 도구의 자료(ECOS 대용), 정답_ 시트는 채점용.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import openpyxl

from pathfinder.domain.models import Claim, LineItem
from pathfinder.settings import TESTSET_100
from pathfinder.tools.fx import FxTable

# 정답 라벨 → 우리 Category 표기
GOLD_CATEGORY_ALIASES = {"기타(비자)": "비자수수료"}


@dataclass(frozen=True)
class GoldLine:
    claim_id: str
    line_no: int
    category: str
    defect_code: str
    allowed_krw: int
    correct_krw: int | None
    holiday: bool


@dataclass(frozen=True)
class GoldClaim:
    claim_id: str
    verdict: str
    subtotal: int
    total: int
    defect_types: str            # "D1 D3" 형태 (결함 유형(계산))
    design_code: str | None
    design_memo: str | None
    set_name: str
    d6: int

    @property
    def defect_set(self) -> set[str]:
        return set(self.defect_types.split()) if self.defect_types else set()


@dataclass
class TestSet:
    claims: list[Claim]
    fx: FxTable
    gold_lines: dict[tuple[str, int], GoldLine]
    gold_claims: dict[str, GoldClaim]

    def subset(self, which: str) -> list[Claim]:
        if which == "all":
            return self.claims
        name = {"basic": "기본", "hard": "고난도"}[which]
        return [c for c in self.claims if c.set_name == name]


def _d(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def _yn(v) -> bool | None:
    s = (str(v).strip() if v is not None else "")
    return True if s == "Y" else False if s == "N" else None


def _rows(ws):
    it = ws.iter_rows(values_only=True)
    header = [str(h).strip() if h is not None else "" for h in next(it)]
    for r in it:
        if r[0] is None:
            continue
        yield dict(zip(header, r))


def load_testset(path: str | Path = TESTSET_100) -> TestSet:
    wb = openpyxl.load_workbook(path, data_only=True)

    lines_by_claim: dict[str, list[LineItem]] = {}
    for r in _rows(wb["신청항목"]):
        li = LineItem(
            claim_id=r["신청ID"],
            line_no=int(r["항목번호"]),
            receipt_no=str(r["영수증번호"]),
            item=str(r["신청 항목"]).strip(),
            detail=str(r["내역"] or "").strip(),
            pay_date=_d(r["결제일"]),
            currency=str(r["통화"]).strip(),
            amount_foreign=Decimal(str(r["결제 금액(결제 통화)"])),
            claimed_krw=int(r["신청 원화금액(원)"]),
            has_evidence=_yn(r["증빙 첨부"]) is True,
            check_in=_d(r["체크인"]),
            check_out=_d(r["체크아웃"]),
            note=(str(r["비고"]).strip() if r.get("비고") else None),
        )
        lines_by_claim.setdefault(li.claim_id, []).append(li)

    claims: list[Claim] = []
    for r in _rows(wb["신청건"]):
        cid = r["신청ID"]
        claims.append(
            Claim(
                claim_id=cid,
                domestic=(r["활동구분"] == "국내"),
                country=r["국가"] or "",
                city=r["도시"] or "",
                event_start=_d(r["학회 시작일"]),
                event_end=_d(r["학회 종료일"]),
                depart=_d(r["출발일"]),
                return_=_d(r["복귀일"]),
                schedule_changed=_yn(r["일정 변경"]) is True,
                reason_doc=_yn(r["사유서 첨부"]),
                lines=lines_by_claim.get(cid, []),
                title=r["활동명(가상)"],
                activity_type=r.get("활동 유형"),
                set_name=r.get("세트"),
                other_support_krw=int(r.get("타 기관 지원금(원)") or 0),
            )
        )

    rates: dict[tuple[str, date], Decimal] = {}
    units: dict[str, int] = {}
    for r in _rows(wb["환율표"]):
        cur = str(r["통화"]).strip()
        rates[(cur, _d(r["고시일"]))] = Decimal(str(r["매매기준율(원, 가상)"]))
        units[cur] = int(r["단위"] or 1)

    gold_lines: dict[tuple[str, int], GoldLine] = {}
    for r in _rows(wb["정답_항목"]):
        cat = str(r["정답 항목(분류)"]).strip()
        g = r["정답 원화(원)"]
        gold_lines[(r["신청ID"], int(r["항목번호"]))] = GoldLine(
            claim_id=r["신청ID"],
            line_no=int(r["항목번호"]),
            category=GOLD_CATEGORY_ALIASES.get(cat, cat),
            defect_code=(r["결함 코드"] or "").strip(),
            allowed_krw=int(r["인정 원화(원)"] or 0),
            correct_krw=int(g) if isinstance(g, (int, float)) else None,
            holiday=r.get("공휴일 여부") == "Y",
        )

    gold_claims: dict[str, GoldClaim] = {}
    for r in _rows(wb["정답_신청건"]):
        gold_claims[r["신청ID"]] = GoldClaim(
            claim_id=r["신청ID"],
            verdict=r["판정(정답)"],
            subtotal=int(r["인정 소계(원)"]),
            total=int(r["인정 총액(원)"]),
            defect_types=(r["결함 유형(계산)"] or "").strip(),
            design_code=r.get("설계 코드"),
            design_memo=r.get("설계 메모"),
            set_name=r.get("세트"),
            d6=int(r.get("D6") or 0),
        )

    return TestSet(claims=claims, fx=FxTable(rates, units), gold_lines=gold_lines, gold_claims=gold_claims)
