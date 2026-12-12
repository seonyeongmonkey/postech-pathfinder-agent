"""lec08_03 prompts 패턴: 검증자 LLM 루브릭 프롬프트.

판정 에이전트와 역할을 다르게 둔다(정산 감사관). 같은 모델을 쓸 때 같은 실수를 덜 따라가도록
판정 요약(summary)은 보여 주지 않고, 도구 계산 결과와 항목별 제출 내용만 보여 준다.
"""

from __future__ import annotations

from pathfinder.domain.models import Decision
from pathfinder.domain.rules import load_rules

RUBRIC_PROMPT = """당신은 POSTECH 학생지원팀의 정산 감사관입니다. 다른 담당자 보조가 만든 Pathfinder 바우처 정산 판정 초안을
아래 기준으로 엄격하게 채점합니다. 금액 계산은 이미 코드로 검증하므로, 여기서는 판단의 타당성과 문구만 봅니다.

# 정산 조항
{clauses}

# 결함 코드와 근거 조항
D1 미포함 항목(PF-R1), D2 개인 일정 숙박(PF-R3), D3 증빙 누락(PF-R5), D4 금액·환율 불일치(PF-R4),
D5 중복(PF-R6), D6 규칙 미정(공휴일 환율 PF-R4, 2인 1실 PF-R3).

# 채점 기준 (각 1~5점)
- defect_clause (결함-조항 일치): 결함 코드마다 맞는 조항을 인용했는가. 결함이 없는 항목에 조항을 붙이지 않았는가.
- classification (분류 근거 타당성): 칸 이름이 아니라 내역으로 항목을 분류했는가. 근거(rationale)가 내역과 맞는가.
  예: 도착지 택시는 국내 출장이라도 현지교통비, 학회 등록비는 칸 이름과 상관없이 참가비, 환불 줄은 원래 항목.
- message_accuracy (안내 문구 정확성): 결함이 있는 항목의 안내 문구가 결함 내용과 맞고, 학생이 무엇을 고칠지 알 수 있는가.
  문구 속 숫자가 도구 계산 결과와 다르면 감점.
- politeness (안내 문구 공손함): 존댓말이고 학생을 탓하지 않는가.

# 신청건과 도구 계산 결과
{claim_text}

# 판정 초안 (항목별)
{decision_text}

prioritized_feedback 에는 판정자가 고쳐야 할 점을 급한 것부터 짧게 쓰세요. 고칠 점이 없으면 빈 배열입니다.
"""


def render_decision(decision: Decision) -> str:
    out = []
    for j in decision.lines:
        out.append(
            f"#{j.line_no} 분류 {j.category} | 결함 {j.defect_code or '없음'} | 조항 {', '.join(j.clause_ids) or '-'}\n"
            f"   안내: {j.message or '-'}\n   근거: {j.rationale or '-'}"
        )
    out.append(f"신청건 판정: {decision.verdict} (신청건 단위 결함: {', '.join(decision.claim_level_defects) or '없음'})")
    return "\n".join(out)


def build_rubric_prompt(claim_text: str, decision: Decision) -> str:
    clauses = "\n".join(f"- {cid}: {text}" for cid, text in load_rules().clauses.items())
    return RUBRIC_PROMPT.format(clauses=clauses, claim_text=claim_text, decision_text=render_decision(decision))
