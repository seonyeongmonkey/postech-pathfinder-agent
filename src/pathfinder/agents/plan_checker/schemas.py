"""lec05 구성(schemas.py): 계획서 심사 보조 결과. 숫자 필드는 없다(날짜·금액은 PlanCalc 에서).
확인할 점(학회 미조회, 날짜 불일치, 한도 초과 등)은 사실 판단이라 코드(plan_checks.plan_flags)가 만든다."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

MajorFit = Literal["관련 높음", "관련 있음", "확인 필요"]


class PlanReview(BaseModel):
    summary: str                         # 담당자용 핵심 요약 (3~5문장)
    major_fit: MajorFit                  # 전공-학회 분야 관련성 의견 (참고용, 심사 판단 아님)
    major_fit_reason: str
    row_messages: dict[int, str] = Field(default_factory=dict)  # 미지원 예산 줄 → 학생 안내 문구
