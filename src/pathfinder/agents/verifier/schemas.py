"""lec05 구성(schemas.py) + lec08_03 CriterionScore: 검증 결과 스키마."""

from __future__ import annotations

from pydantic import BaseModel, Field

RUBRIC_CRITERIA = {
    "defect_clause": "결함-조항 일치",
    "classification": "분류 근거 타당성",
    "message_accuracy": "안내 문구 정확성",
    "politeness": "안내 문구 공손함",
}


class CriterionScore(BaseModel):
    score: int = Field(ge=1, le=5, description="1=매우 미흡, 2=미흡, 3=보통, 4=우수, 5=매우 우수")
    reason: str = Field(description="점수를 준 구체적 근거(항목 번호를 들어)")


class RubricResult(BaseModel):
    """LLM 루브릭 응답 (OpenAI 구조화 출력용으로 기준을 필드로 둔다)."""

    defect_clause: CriterionScore
    classification: CriterionScore
    message_accuracy: CriterionScore
    politeness: CriterionScore
    prioritized_feedback: list[str] = Field(description="고칠 점, 급한 것부터. 없으면 빈 배열")


class CodeIssue(BaseModel):
    line_no: int | None          # None 이면 신청건 단위
    kind: str                    # category | defect | verdict
    submitted: str
    expected: str
    reason: str

    def text(self) -> str:
        where = f"#{self.line_no}" if self.line_no is not None else "신청건"
        return f"{where} {self.kind}: 제출 '{self.submitted or '없음'}', 도구 계산 기준 '{self.expected or '없음'}' — {self.reason}"


class VerificationResult(BaseModel):
    code_score: float                       # 코드 재계산과 일치한 검사 비율 (분류 지원 여부, 결함 코드, 판정)
    rubric: dict[str, CriterionScore]
    rubric_norm: float | None               # (평균-1)/4, LLM 실패 시 None
    score: float                            # 0.7*code + 0.3*rubric_norm
    hard_fail: bool                         # 승인인데 재계산 불일치
    passed: bool                            # score >= threshold and not hard_fail
    feedback: str
    code_issues: list[CodeIssue] = Field(default_factory=list)
    rubric_feedback: list[str] = Field(default_factory=list)
    usage: dict = Field(default_factory=dict)
    category_flags: list[CodeIssue] = Field(default_factory=list)  # 재판정 없이 담당자에게 보일 '분류 확인 필요'

