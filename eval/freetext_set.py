"""자유 서술 평가 세트: 규칙(칸 이름 + 내역 키워드)으로는 분류가 안 되는 내역.

테스트셋 100건은 규칙으로 정답을 만들어 rules 모드가 100%다. 그래서 LLM이 필요한 곳을 따로 잰다.
기본 세트의 승인 건(결함 없음)에서 한 줄(또는 두 줄)의 칸 이름·내역만 바꾼다. 금액·결제일·증빙은 그대로 둔다.

- A형(숨은 지원 항목): 지원 항목인데 칸이 '기타'·'현지교통비'이거나 영어·약칭이라 키워드에 안 걸린다.
  규칙은 미지원(D1)으로 보아 잘못된 정정요청을 낸다. 정답은 결함 없음(승인).
- B형(숨은 미지원 항목): 미지원 항목을 지원 칸에 적었거나, 국내 지명 키워드가 있지만 실제로는 현지 비용이다.
  규칙은 칸 이름·키워드를 믿고 놓쳐 잘못된 승인을 낸다. 정답은 D1(정정요청).

정답 분류는 설계자(우리)가 PF-R1(항목 판단은 칸 이름이 아니라 내역으로)에 따라 붙였다. 담당자 검토로 확인할 대상이다.
정답 금액·판정은 정답 분류를 넣고 같은 결정적 규칙 엔진으로 계산한다(LLM 없음).
"""

from __future__ import annotations

from dataclasses import dataclass

from pathfinder.domain.decision import rules_decide
from pathfinder.domain.rules import load_rules
from pathfinder.parsers.testset import GOLD_CATEGORY_ALIASES, GoldClaim, GoldLine, TestSet, load_testset
from pathfinder.tools.checks import classify_item
from pathfinder.tools.inspect_lines import compute_line_calcs

SET_NAME = "자유서술"


@dataclass(frozen=True)
class Edit:
    line_no: int
    item: str          # 바꾼 칸 이름
    detail: str        # 바꾼 내역
    gold: str          # 정답 분류


# (새 ID, 원본 신청건, 유형, 바꾼 줄들, 설계 메모)
VARIANTS: list[tuple[str, str, str, list[Edit], str]] = [
    # ── A형: 숨은 지원 항목 (규칙 → 잘못된 정정요청) ──
    ("FT-01", "PF-012", "A", [Edit(1, "기타", "Conference pass – student member (early bird)", "참가비")], "영어 참가비, 기타 칸"),
    ("FT-02", "PF-019", "A", [Edit(4, "기타", "Allianz Travel 해외 여행자 플랜 (7일)", "보험료")], "'보험' 없는 보험 상품명"),
    ("FT-03", "PF-024", "A", [Edit(2, "기타", "Peach Aviation ICN→KIX 왕복 e-ticket", "항공료")], "항공사명만 있는 항공권"),
    ("FT-04", "PF-041", "A", [Edit(3, "기타", "Marriott Downtown Chicago 3 nights (Booking.com)", "숙박비")], "호텔 체인명만 있는 숙박"),
    ("FT-05", "PF-015", "A", [Edit(5, "현지교통비", "Pohang Express Bus Terminal → Incheon Airport limousine (round trip)", "국내교통비")], "영어로 적은 포항-인천공항 리무진"),
    ("FT-06", "PF-008", "A", [Edit(5, "현지교통비", "Shingyeongju Stn → Gimhae Intl Airport shuttle bus", "국내교통비")], "영어로 적은 신경주-김해공항 셔틀"),
    ("FT-07", "PF-023", "A", [Edit(1, "기타", "Symposium admission fee (student)", "참가비")], "admission 표현"),
    ("FT-08", "PF-045", "A", [Edit(4, "기타", "AXA 해외 체류 상해 플랜", "보험료")], "상해 플랜"),
    ("FT-09", "PF-055", "A", [Edit(2, "기타", "Lufthansa ICN-VIE return ticket", "항공료")], "항공사명 + ticket"),
    ("FT-10", "PF-032", "A", [Edit(3, "기타", "Hilton Garden Inn Mission Valley 4 nights", "숙박비")], "Inn"),
    ("FT-11", "PF-059", "A", [Edit(5, "현지교통비", "AREX express Seoul Stn → ICN T1 (round trip)", "국내교통비")], "공항철도 영어 약칭"),
    ("FT-12", "PF-002", "A", [Edit(1, "기타", "학술대회 사전 접수비 (학부생)", "참가비")], "'접수비' 표현"),
    # ── B형: 숨은 미지원 항목 (규칙 → 잘못된 승인) ──
    ("FT-13", "PF-010", "B", [Edit(4, "보험료", "제주 렌터카 대여료 (3일)", "현지교통비")], "보험료 칸의 렌터카"),
    ("FT-14", "PF-012", "B", [Edit(4, "보험료", "비자 발급 대행 수수료", "비자수수료")], "보험료 칸의 비자 대행"),
    ("FT-15", "PF-008", "B", [Edit(5, "국내교통비", "제주공항 → 숙소 렌터카 대여 (2일)", "현지교통비")], "국내 지명이 있는 도착지 렌터카"),
    ("FT-16", "PF-040", "B", [Edit(5, "국내교통비", "인천공항 환전소 환전 수수료", "기타")], "인천공항 키워드, 교통 아님"),
    ("FT-17", "PF-036", "B", [Edit(1, "참가비", "학회 공식 투어 프로그램 (샌디에이고 항구 크루즈)", "기타")], "참가비 칸의 관광 프로그램"),
    ("FT-18", "PF-042", "B", [Edit(1, "참가비", "학회 갈라 디너 티켓", "식비")], "참가비 칸의 디너 티켓"),
    ("FT-19", "PF-046", "B", [Edit(2, "항공료", "기내 Wi-Fi 이용권", "기타")], "항공료 칸의 기내 와이파이"),
    ("FT-20", "PF-047", "B", [Edit(4, "보험료", "휴대폰 해외 로밍 요금제 (7일)", "기타")], "보험료 칸의 로밍"),
    ("FT-21", "PF-055", "B", [Edit(5, "국내교통비", "서울역 물품 보관함 이용료", "기타")], "서울역 키워드, 교통 아님"),
    ("FT-22", "PF-059", "B", [Edit(1, "참가비", "학회장 기념품 (머그컵, 티셔츠)", "기타")], "참가비 칸의 기념품"),
    ("FT-23", "PF-009", "B", [Edit(3, "숙박비", "호텔 조식 뷔페 추가 (3회)", "식비")], "숙박비 칸의 조식"),
    # ── 섞인 경우: A + B 한 건에 ──
    ("FT-24", "PF-017", "AB", [Edit(1, "기타", "Student day ticket (all sessions, Dec 10-12)", "참가비"),
                               Edit(5, "국내교통비", "김포공항 라운지 이용료", "기타")], "영어 참가비 + 김포 키워드 라운지"),
    ("FT-25", "PF-046", "AB", [Edit(4, "기타", "Chubb overseas travel cover", "보험료"),
                               Edit(1, "참가비", "학회 리셉션 와인 테이스팅", "식비")], "영어 보험 + 참가비 칸 리셉션"),
]


def build_freetext_set(base: TestSet | None = None) -> TestSet:
    ts = base or load_testset()
    rules = load_rules()
    by_id = {c.claim_id: c for c in ts.claims}
    claims, gold_lines, gold_claims = [], {}, {}
    for new_id, src, kind, edits, memo in VARIANTS:
        orig = by_id[src]
        emap = {e.line_no: e for e in edits}
        lines = [
            l.model_copy(update={"claim_id": new_id, "item": emap[l.line_no].item, "detail": emap[l.line_no].detail})
            if l.line_no in emap else l.model_copy(update={"claim_id": new_id})
            for l in orig.lines
        ]
        claim = orig.model_copy(update={"claim_id": new_id, "lines": lines, "set_name": SET_NAME})
        calcs = compute_line_calcs(claim, ts.fx, rules)
        # 정답 분류(오라클)를 넣고 같은 규칙 엔진으로 정답 금액·판정을 계산
        for l in claim.lines:
            if l.line_no in emap:
                gold_cat = emap[l.line_no].gold
            else:
                g = ts.gold_lines[(src, l.line_no)].category
                gold_cat = GOLD_CATEGORY_ALIASES.get(g, g)
            calcs[l.line_no].category_hint = gold_cat
        d = rules_decide(claim, calcs, rules)
        for j in d.lines:
            c = calcs[j.line_no]
            gold_lines[(new_id, j.line_no)] = GoldLine(new_id, j.line_no, j.category, j.defect_code,
                                                       d.allowed_krw[j.line_no], c.correct_krw, c.holiday)
        defects = " ".join(sorted(d.defect_codes()))
        gold_claims[new_id] = GoldClaim(new_id, d.verdict, d.subtotal, d.total, defects, kind, memo, SET_NAME,
                                        int("D6" in d.defect_codes()))
        claims.append(claim)
    return TestSet(claims=claims, fx=ts.fx, gold_lines=gold_lines, gold_claims=gold_claims)


def rule_blind_spots(ts: TestSet) -> list[str]:
    """설계 확인: 바꾼 줄마다 규칙 분류가 정답과 다른지 (다르지 않으면 이 세트에 넣을 이유가 없다)."""
    rules = load_rules()
    out = []
    for new_id, _, _, edits, _ in VARIANTS:
        for e in edits:
            cat, _ = classify_item(e.item, e.detail, rules)
            if cat == e.gold:
                out.append(f"{new_id} #{e.line_no}: 규칙도 '{cat}'로 맞힘")
    return out
