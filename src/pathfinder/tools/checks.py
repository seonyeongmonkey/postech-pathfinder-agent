"""lec04_02 도구 패턴(결정적 확인 도구): 지원 항목, 항목 분류, 공휴일, 중복, 규칙 미정 비고.

항목 판단은 칸 이름이 아니라 내역으로 한다(PF-R1). 여기의 키워드 분류는 rules 모드의 기준이고,
키워드로 정해지지 않는 내역은 LLM 모드에서 판정 에이전트가 읽고 분류한다.
"""

from __future__ import annotations

from datetime import date
from typing import Iterable

from pathfinder.domain.models import LineItem
from pathfinder.domain.rules import Rules, load_rules


def is_supported(category: str, rules: Rules | None = None) -> bool:
    rules = rules or load_rules()
    return category in rules.supported_items


def classify_transport(detail: str, rules: Rules | None = None) -> tuple[str, str | None]:
    """교통비 내역 → (국내교통비|현지교통비, 걸린 키워드). 국내 키워드가 없으면 현지교통비, 키워드 None.
    택시 등 override 키워드가 있으면 국내 지명이 있어도 현지교통비 (PF-R1)."""
    rules = rules or load_rules()
    for kw in rules.local_transport_override_keywords:
        if kw in (detail or ""):
            return "현지교통비", kw
    for kw in rules.domestic_transport_keywords:
        if kw in (detail or ""):
            return "국내교통비", kw
    return "현지교통비", None


def classify_by_detail(detail: str, rules: Rules | None = None) -> tuple[str, str | None]:
    """내역 키워드로 항목 분류. 못 정하면 ('기타', None)."""
    rules = rules or load_rules()
    text = detail or ""
    for category, keywords in rules.detail_keywords:
        for kw in keywords:
            if kw in text:
                if category == "현지교통비":
                    return classify_transport(text, rules)[0], kw
                return category, kw
    cat, kw = classify_transport(text, rules)
    if kw:
        return cat, kw
    return "기타", None


def classify_item(item: str, detail: str, rules: Rules | None = None) -> tuple[str, str]:
    """칸 이름 + 내역 → (정산 항목, 분류 근거)."""
    rules = rules or load_rules()
    col = rules.item_aliases.get(item, item)
    if col in rules.transport_columns:
        cat, kw = classify_transport(detail, rules)
        basis = f"교통 내역 키워드 '{kw}'" if kw else "국내 구간 키워드 없음 → 현지교통비"
        return cat, basis
    if col in rules.supported_items or col == "식비":
        return col, f"칸 이름 '{item}'"
    cat, kw = classify_by_detail(detail, rules)
    basis = f"내역 키워드 '{kw}'" if kw else "내역으로 분류 불가 → 기타"
    return cat, basis


def is_holiday(d: date | None, rules: Rules | None = None) -> bool:
    rules = rules or load_rules()
    return d is not None and d in rules.holidays


def undecided_note(note: str | None, rules: Rules | None = None) -> str | None:
    """비고에 규칙 미정 키워드('2인 1실' 등)가 있으면 그 키워드."""
    rules = rules or load_rules()
    for kw in rules.undecided_note_keywords:
        if note and kw in note:
            return kw
    return None


def duplicate_receipts(lines: Iterable[LineItem]) -> set[int]:
    """같은 신청 안에서 같은 영수증 번호의 두 번째 이후 줄 번호 (PF-R6, 칸 이름이 달라도)."""
    seen: set[tuple[str, str]] = set()
    dup: set[int] = set()
    for line in lines:
        key = (line.claim_id, line.receipt_no)
        if key in seen:
            dup.add(line.line_no)
        seen.add(key)
    return dup
