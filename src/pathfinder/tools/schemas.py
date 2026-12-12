"""lec04_02 schemas.py 패턴: 도구 입력의 pydantic 스키마와 OpenAI strict JSON schema.

strict 모드는 모든 속성이 required 이고 additionalProperties=false 여야 한다.
"""

from __future__ import annotations

from typing import get_args

from pydantic import BaseModel

from pathfinder.domain.models import Category, DefectCode

CATEGORIES = list(get_args(Category))
DEFECT_CODES = list(get_args(DefectCode))
CLAUSE_IDS = ["PF-R1", "PF-R2", "PF-R3", "PF-R4", "PF-R5", "PF-R6"]


class InspectLinesInput(BaseModel):
    claim_id: str


class SearchRulesInput(BaseModel):
    query: str


class SearchCasesInput(BaseModel):
    query: str
    item: str
    defect: str


class LineJudgementInput(BaseModel):
    line_no: int
    category: str
    defect_code: str
    clause_ids: list[str]
    message: str
    rationale: str


class SubmitDecisionInput(BaseModel):
    lines: list[LineJudgementInput]
    summary: str


def obj(properties: dict, **extra) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
        **extra,
    }


INSPECT_LINES_PARAMS = obj({"claim_id": {"type": "string", "description": "신청ID (예: PF-015)"}})

SEARCH_RULES_PARAMS = obj({
    "query": {"type": "string", "description": "찾을 단어 또는 조항 ID (예: '숙박', 'PF-R4'). 빈 문자열이면 전체"},
})

SEARCH_CASES_PARAMS = obj({
    "query": {"type": "string", "description": "내역 또는 상황 설명 (예: '공항-숙소 택시')"},
    "item": {"type": "string", "description": "정산 항목 (모르면 빈 문자열)"},
    "defect": {"type": "string", "description": "결함 코드 (모르면 빈 문자열)"},
})

SUBMIT_DECISION_PARAMS = obj({
    "lines": {
        "type": "array",
        "description": "신청건의 모든 항목에 대해 하나씩. 금액은 넣지 않는다(시스템이 계산).",
        "items": obj({
            "line_no": {"type": "integer"},
            "category": {"type": "string", "enum": CATEGORIES,
                         "description": "내역으로 판단한 실제 정산 항목"},
            "defect_code": {"type": "string", "enum": DEFECT_CODES,
                            "description": "우선순위로 고른 결함 코드 하나, 없으면 빈 문자열"},
            "clause_ids": {"type": "array", "items": {"type": "string", "enum": CLAUSE_IDS},
                           "description": "결함의 근거 조항 ID. 결함이 없으면 빈 배열"},
            "message": {"type": "string",
                        "description": "학생 안내 문구(존댓말, 한 문장). 결함이 없으면 빈 문자열"},
            "rationale": {"type": "string", "description": "분류·결함 판단 근거(한 문장)"},
        }),
    },
    "summary": {"type": "string", "description": "담당자용 판정 요약(한두 문장)"},
})
