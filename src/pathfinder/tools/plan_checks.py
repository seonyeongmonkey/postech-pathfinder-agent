"""lec04_02 도구 패턴(결정적 계산 도구): 계획서 확인 사항 계산.

- 학회 조회: 가상 학회 목록(data/samples/conferences.yaml)에서 찾는다. 테스트셋 학회는 모두 가상이라
  웹 검색 대신 이 목록을 쓴다. 운영 시에는 ConferenceRegistry 의 데이터 원천만 웹 검색으로 바꾼다.
- 날짜·도시 비교, 일정 일수, 예산 합계·한도, 소요예산 항목 분류는 모두 코드로 한다.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import yaml

from pathfinder.domain.models import BudgetRowCheck, ConferenceMatch, Plan, PlanCalc
from pathfinder.domain.rules import Rules, load_rules
from pathfinder.settings import DATA_DIR
from pathfinder.tools.checks import classify_item

CONFERENCES_YAML = DATA_DIR / "samples" / "conferences.yaml"


def _norm(name: str) -> str:
    name = re.sub(r"\(가상\)", "", name)
    return re.sub(r"[^0-9a-z가-힣]+", " ", name.lower()).strip()


class ConferenceRegistry:
    def __init__(self, path: str | Path = CONFERENCES_YAML) -> None:
        self.items = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or []

    def lookup(self, name: str) -> dict | None:
        key = _norm(name)
        for c in self.items:
            if _norm(c["name"]) == key:
                return c
        return None


def match_conference(plan: Plan, registry: ConferenceRegistry) -> ConferenceMatch:
    c = registry.lookup(plan.conference_name)
    if c is None:
        return ConferenceMatch(found=False)
    start, end = date.fromisoformat(str(c["start"])), date.fromisoformat(str(c["end"]))
    return ConferenceMatch(
        found=True, name=c["name"], field=c.get("field"), country=c.get("country"), city=c.get("city"),
        start=start, end=end, source=c.get("source"),
        dates_match=(start == plan.event_start and end == plan.event_end),
        city_match=(c.get("city") == plan.city and c.get("country") == plan.country),
    )


def plan_form_category(item: str, detail: str, rules: Rules) -> tuple[str, str]:
    """계획서 칸 이름 → 정산 항목. 기타·교통비는 내역으로 다시 분류한다 (PF-R1: 내역 기준)."""
    col = rules.form_rows.get("plan", {}).get(item, item)
    return classify_item(col, detail, rules)


def compute_plan_calc(plan: Plan, registry: ConferenceRegistry | None = None, rules: Rules | None = None) -> PlanCalc:
    rules = rules or load_rules()
    registry = registry or ConferenceRegistry()
    rows = []
    for r in plan.budget:
        cat, basis = plan_form_category(r.item, r.detail, rules)
        rows.append(BudgetRowCheck(row_no=r.row_no, category=cat, basis=basis, supported=cat in rules.supported_items))
    total = sum(r.amount_krw for r in plan.budget)
    return PlanCalc(
        conference=match_conference(plan, registry),
        trip_days=(plan.return_ - plan.depart).days + 1,
        event_days=(plan.event_end - plan.event_start).days + 1,
        extra_days_before=max(0, (plan.event_start - plan.depart).days),
        extra_days_after=max(0, (plan.return_ - plan.event_end).days),
        travel_covers_event=plan.depart <= plan.event_start and plan.return_ >= plan.event_end,
        budget_total=total,
        over_limit=total > rules.limit_krw,
        rows=rows,
    )


def plan_flags(plan: Plan, calc: PlanCalc, rules: Rules | None = None) -> list[str]:
    """담당자가 계획서를 볼 때 확인할 점. 사실 판단이라 코드로 만든다(LLM은 쓰지 않는다)."""
    rules = rules or load_rules()
    c, out = calc.conference, []
    if not c.found:
        why = f" ({c.source})" if c.source else ""
        out.append(f"학회 목록과 웹 검색에서 확인하지 못했습니다{why}. 학회 이름과 개최 여부를 직접 확인해 주십시오.")
    else:
        if c.source and c.source.startswith("웹 검색"):
            out.append("학회 정보는 웹 검색 결과에서 읽은 값입니다. 원문을 한 번 확인해 주십시오.")
        if not c.dates_match:
            out.append(f"계획서의 학회 기간({plan.event_start}~{plan.event_end})이 조회된 기간({c.start}~{c.end})과 다릅니다.")
        if not c.city_match:
            where = " ".join(x for x in (c.country, c.city) if x)
            out.append(f"계획서의 개최지({plan.country} {plan.city})가 조회된 개최지({where})와 다릅니다.")
    if not calc.travel_covers_event:
        out.append("출국~귀국 기간이 학회 기간을 다 포함하지 않습니다.")
    before, after = rules.nights_before, 1  # 숙박 인정: 시작 전날 밤 ~ 마지막 날 밤 → 출국은 시작 전날, 귀국은 종료 다음 날까지
    if calc.extra_days_before > before or calc.extra_days_after > after:
        out.append(f"학회 전 {calc.extra_days_before}일, 학회 후 {calc.extra_days_after}일 일정이 있습니다. "
                   "정산 때 숙박 인정 기간 밖의 숙박은 지원되지 않습니다(계획서 단계에서는 참고만).")
    if calc.over_limit:
        out.append(f"소요예산 합계 {calc.budget_total:,}원이 1회 한도 {rules.limit_krw:,}원을 넘습니다.")
    if rows := calc.unsupported_rows:
        names = ", ".join(f"{r.row_no}번 {r.category}" for r in rows)
        out.append(f"지원하지 않는 예산 항목이 {len(rows)}건 있습니다({names}). 승인하시면 학생에게 정정 메일을 보냅니다.")
    if plan.activity_type != "학회":
        out.append(f"활동 유형이 {plan.activity_type}입니다. 일정이 바뀌면 사유서가 필요합니다.")
    return out


def render_plan(plan: Plan, calc: PlanCalc) -> str:
    """LLM과 담당자에게 보여 줄 계획서 + 계산 결과."""
    c = calc.conference
    lines = [
        f"계획서 {plan.plan_id} | {plan.student_name}, {plan.department} {plan.year or '-'}학년 | 활동 유형 {plan.activity_type}",
        f"활동명: {plan.title}",
        f"학회: {plan.conference_name} | {plan.country} {plan.city} | {plan.event_start} ~ {plan.event_end} ({calc.event_days}일)",
        f"출국~귀국: {plan.depart} ~ {plan.return_} ({calc.trip_days}일, 학회 전 {calc.extra_days_before}일, 학회 후 {calc.extra_days_after}일)"
        + ("" if calc.travel_covers_event else " | 출국~귀국 기간이 학회 기간을 다 포함하지 않음"),
        f"목적: {plan.purpose}",
        "",
        "학회 조회 결과:",
    ]
    if not c.found:
        lines.append("  - 학회 목록에서 찾지 못함 (이름이 다르거나 없는 학회일 수 있음, 담당자 확인 필요)")
    else:
        lines.append(f"  - {c.name} | 분야: {c.field} | {c.country} {c.city} | {c.start} ~ {c.end} | 출처 {c.source}")
        lines.append(f"  - 계획서와 날짜 {'일치' if c.dates_match else '불일치'}, 개최지 {'일치' if c.city_match else '불일치'}")
    lines += ["", f"소요예산 (합계 {calc.budget_total:,}원, 한도 {'초과' if calc.over_limit else '이내'}):"]
    by_no = {r.row_no: r for r in calc.rows}
    for r in plan.budget:
        k = by_no[r.row_no]
        lines.append(
            f"  {r.row_no}. [{r.item}] {r.detail}: {r.amount_krw:,}원 → {k.category} "
            f"({'지원' if k.supported else '미지원'}, 근거: {k.basis})"
        )
    flags = plan_flags(plan, calc)
    lines += ["", "확인할 점 (코드 계산):"] + [f"  - {f}" for f in flags or ["없음"]]
    return "\n".join(lines)
