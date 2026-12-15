"""도메인 모델 (CLAUDE.md 11장 핵심 인터페이스). 금액은 원 단위 int, 외화는 Decimal."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

Category = Literal[
    "참가비", "항공료", "숙박비", "보험료", "국내교통비",
    "식비", "현지교통비", "비자수수료", "기타",
]
DefectCode = Literal["", "D1", "D2", "D3", "D4", "D5", "D6"]
Verdict = Literal["승인", "정정요청", "담당자확인"]


class LineItem(BaseModel):
    claim_id: str
    line_no: int
    receipt_no: str
    item: str                 # 신청 항목(칸 이름)
    detail: str               # 내역
    pay_date: date
    currency: str
    amount_foreign: Decimal
    claimed_krw: int
    has_evidence: bool
    check_in: date | None = None
    check_out: date | None = None
    note: str | None = None   # 비고 ("2인 1실" 등)


class Claim(BaseModel):
    claim_id: str
    domestic: bool
    country: str
    city: str
    event_start: date
    event_end: date
    depart: date
    return_: date
    schedule_changed: bool
    reason_doc: bool | None   # 사유서 첨부, '-'(해당 없음)은 None
    lines: list[LineItem]
    # 테스트셋 부가 정보 (판정에는 쓰지 않음)
    title: str | None = None
    activity_type: str | None = None
    set_name: str | None = None


class LineCalc(BaseModel):
    """도구가 계산한 값. LLM은 읽기만 한다."""

    line_no: int
    fx_date: date | None = None
    fx_rate: Decimal | None = None
    fx_unit: int = 1
    correct_krw: int | None = None          # 결제일 환율로 계산한 원화
    nights_total: int | None = None
    nights_ok: int | None = None
    lodging_ok_from: date | None = None     # 인정 체크인 하한 (시작 전날)
    lodging_ok_to: date | None = None       # 인정 체크아웃 상한 (종료 다음 날)
    prorated_krw: int | None = None         # 초과 박이 있을 때 correct_krw × 인정/총 박수
    duplicate: bool = False                 # 같은 신청 안에서 두 번째 이후 영수증
    holiday: bool = False                   # 환율 적용일이 공휴일
    undecided_note: str | None = None       # 비고에 규칙 미정 키워드('2인 1실')
    transport_hint: str | None = None       # 교통 키워드 분류 근거 (예: "국내교통비(키워드: 포항)")
    category_hint: str | None = None        # 결정적 분류 결과 (rules 모드 분류)
    category_basis: str | None = None       # 분류 근거
    blind_category: str | None = None       # 칸 이름을 가리고 내역만 본 LLM 분류 (tools/blind_classify.py)
    blind_reason: str | None = None


class LineJudgement(BaseModel):
    """LLM이 submit_decision 으로 제출하는 항목 판정 (rules 모드는 코드가 만든다)."""

    line_no: int
    category: Category
    defect_code: DefectCode
    clause_ids: list[str] = Field(default_factory=list)
    message: str = ""
    rationale: str = ""


class Decision(BaseModel):
    """decision.compute_allowed 가 완성한다."""

    claim_id: str
    lines: list[LineJudgement]
    allowed_krw: dict[int, int]
    subtotal: int
    total: int
    claim_level_defects: list[str]          # 사유서 누락 D3, 한도 D5
    claim_level_messages: list[str] = Field(default_factory=list)
    verdict: Verdict
    summary: str = ""

    def defect_codes(self) -> set[str]:
        """줄 단위 + 신청건 단위 결함 코드 집합."""
        return {j.defect_code for j in self.lines if j.defect_code} | set(self.claim_level_defects)


# ── 계획서 단계 (심사 보조) ─────────────────────────────────
class BudgetRow(BaseModel):
    row_no: int
    item: str                 # 계획서 '7. 소요예산' 칸 이름
    detail: str
    amount_krw: int


class Plan(BaseModel):
    plan_id: str
    claim_id: str | None = None          # 활동 후 정산 신청건
    student_name: str
    department: str
    year: int | None = None
    activity_type: str = "학회"
    title: str
    conference_name: str
    country: str
    city: str
    event_start: date
    event_end: date
    depart: date
    return_: date
    purpose: str = ""
    budget: list[BudgetRow]


class BudgetRowCheck(BaseModel):
    """소요예산 한 줄의 코드 분류 결과."""

    row_no: int
    category: str
    basis: str
    supported: bool


class ConferenceMatch(BaseModel):
    """학회 조회 결과와 계획서 비교 (날짜·도시 비교는 코드)."""

    found: bool
    name: str | None = None
    field: str | None = None
    country: str | None = None
    city: str | None = None
    start: date | None = None
    end: date | None = None
    source: str | None = None
    dates_match: bool | None = None
    city_match: bool | None = None


class PlanCalc(BaseModel):
    """계획서에 대해 코드가 계산한 값. LLM은 읽기만 한다."""

    conference: ConferenceMatch
    trip_days: int                    # 출국일~귀국일 (양 끝 포함)
    event_days: int
    extra_days_before: int            # 학회 시작 전 출국 일수
    extra_days_after: int             # 학회 종료 후 귀국 일수
    travel_covers_event: bool
    budget_total: int
    over_limit: bool
    rows: list[BudgetRowCheck]

    @property
    def unsupported_rows(self) -> list[BudgetRowCheck]:
        return [r for r in self.rows if not r.supported]
