"""config/rules.yaml 로더와 조항 조회. 규칙은 이 파일이 아니라 rules.yaml 한 곳에만 둔다."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from typing import Any

from pathfinder.settings import load_yaml


class Rules:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.supported_items: list[str] = list(data["supported_items"])
        self.limit_krw: int = int(data["limit_krw"])
        self.nights_before: int = int(data["lodging"]["nights_before_event"])
        self.nights_after: int = int(data["lodging"]["nights_after_event"])
        self.holidays: set[date] = {date.fromisoformat(str(d)) for d in data.get("holidays", [])}
        self.undecided_note_keywords: list[str] = list(data.get("undecided_note_keywords", []))
        self.domestic_transport_keywords: list[str] = list(data["domestic_transport_keywords"])
        self.local_transport_override_keywords: list[str] = list(
            data.get("local_transport_override_keywords", [])
        )
        self.item_aliases: dict[str, str] = dict(data.get("item_aliases", {}))
        self.transport_columns: list[str] = list(data.get("transport_columns", []))
        self.detail_keywords: list[tuple[str, list[str]]] = [
            (cat, list(kws)) for cat, kws in data.get("detail_keywords", [])
        ]
        self.clauses: dict[str, str] = dict(data["clauses"])
        self.defect_clauses: dict[str, list[str]] = dict(data.get("defect_clauses", {}))
        self.messages: dict[str, str] = dict(data["messages"])
        self.form_rows: dict[str, dict[str, str]] = dict(data.get("form_rows", {}))

    def clause(self, clause_id: str) -> str:
        return self.clauses[clause_id]

    def search(self, query: str) -> list[tuple[str, str]]:
        """조항 ID 또는 본문에 query 단어가 들어 있는 조항. 빈 query 면 전체."""
        words = [w for w in query.split() if w]
        if not words:
            return list(self.clauses.items())
        return [
            (cid, text) for cid, text in self.clauses.items()
            if any(w in cid or w in text for w in words)
        ]

    def message(self, key: str, **kwargs: Any) -> str:
        return self.messages[key].format(**kwargs)


@lru_cache(maxsize=2)
def load_rules(strict: bool = False) -> Rules:
    """strict=True: rules.yaml 의 detail_keywords(내역 키워드 분류)를 끈다.
    PRD에 명시된 국내 교통 키워드만 쓰는 기준선으로, '기타' 칸은 내역과 상관없이 기타(미지원)가 된다."""
    data = dict(load_yaml("rules"))
    if strict:
        data["detail_keywords"] = []
    return Rules(data)
