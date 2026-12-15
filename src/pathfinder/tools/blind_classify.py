"""lec04_02 도구 패턴 + lec08_01 기준 주입: 칸 이름을 가린 내역 분류(blind classification).

자유 서술 실패 분석(eval/reports/freetext_summary.md)에서 판정 에이전트가 학생이 고른 칸 이름에 끌려갔다.
'기타' 칸의 'Lufthansa ICN-VIE return ticket'을 기타로, '보험료' 칸의 '휴대폰 해외 로밍 요금제'를 보험료로 보았다.
품질관리의 블라인드 검사처럼, 편향의 원인(칸 이름)을 가리고 내역만 보여 주어 따로 분류한다.
결과는 inspect_lines 에 '내역만 본 분류'로 함께 보여 준다. 최종 분류는 여전히 판정 에이전트가 정한다.
금액·날짜는 보여 주지 않는다(숫자 판단과 섞이지 않게).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from pathfinder.domain.models import Claim, LineCalc

Category = Literal["참가비", "항공료", "숙박비", "보험료", "국내교통비", "식비", "현지교통비", "비자수수료", "기타"]

PROMPT = """당신은 출장비 영수증 내역을 비용 종류로 분류합니다. 칸 이름은 주어지지 않습니다. 내역 문장만 보고 판단합니다.

분류(정확히 하나):
- 참가비: 학회·심포지엄 등록비, 입장권, conference pass, admission, 접수비 (등록비와 따로 산 만찬·투어·기념품은 아님)
- 항공료: 항공권, e-ticket, 항공사명 + ticket/왕복 (기내 와이파이·라운지·수하물 외 부가 서비스는 아님)
- 숙박비: 호텔·Inn·숙소 객실 요금 (조식·미니바 등 식사는 식비)
- 보험료: 여행자 보험, 상해·체류 보험 플랜, travel cover/insurance (보험사 이름만 있어도 보험 상품이면 보험료)
- 국내교통비: 한국 안에서 포항·출발지와 공항·학회 도시 사이 이동 (KTX, SRT, 고속·시외버스, 공항 리무진, 공항철도 AREX, 셔틀버스)
- 현지교통비: 도착지에서의 이동 (택시, 지하철, 시내버스, 렌터카, 우버), 해외 현지 교통 전부
- 식비: 식사, 음료, 만찬·갈라 디너, 리셉션, 조식
- 비자수수료: 비자·전자여행허가 발급 수수료, 대행 수수료
- 기타: 위 어디에도 맞지 않는 것 (통신·로밍·유심, 환전 수수료, 보관함, 기념품, 관광, 라운지 등)

'(환불)' 표시가 있는 줄은 환불된 원래 비용의 종류로 분류합니다(항공권 환불 → 항공료, 등록비 환불 → 참가비).
출장지: {where}. 영어·약칭·상품명도 무엇을 산 것인지로 판단합니다. reason 은 한 문장입니다."""


class BlindLine(BaseModel):
    line_no: int
    category: Category
    reason: str


class BlindResult(BaseModel):
    lines: list[BlindLine]


async def blind_classify(claim: Claim, model: str | None = None) -> dict[int, BlindLine]:
    from pathfinder.llm.model_selector import ModelSelector, TaskType
    from pathfinder.llm.router import get_router

    model = model or ModelSelector().select(TaskType.EXTRACTION).model
    where = f"{'국내' if claim.domestic else '해외'} {claim.country} {claim.city}"
    body = "\n".join(f"#{l.line_no}: {l.detail}" + (" (환불)" if l.claimed_krw < 0 else "") for l in claim.lines)
    messages = [
        {"role": "system", "content": PROMPT.format(where=where)},
        {"role": "user", "content": f"아래 내역을 모두 분류하세요.\n{body}"},
    ]
    res = await get_router().acompletion_with_response_model(BlindResult, model=model, messages=messages,
                                                             temperature=0)
    return {b.line_no: b for b in res.lines}


async def add_blind_categories(claim: Claim, calcs: dict[int, LineCalc], model: str | None = None) -> None:
    """calcs 에 blind_category 를 채운다. 실패하면 비워 두고 판정은 그대로 진행한다."""
    if all(c.blind_category for c in calcs.values()):
        return
    try:
        out = await blind_classify(claim, model)
    except Exception:  # noqa: BLE001
        return
    for no, b in out.items():
        if no in calcs:
            calcs[no].blind_category = b.category
            calcs[no].blind_reason = b.reason
