"""P4 Ch02 InMemoryStore 패턴: 네임스페이스별 장기 기억. 네임스페이스 ("staff_decisions", 항목).

담당자가 에이전트 초안을 고치거나 담당자확인 건을 결정하면 그 결정을 사례로 남기고,
다음 판정 때 search_cases 도구가 비슷한 사례를 찾아 보여 준다.
"""

from __future__ import annotations

from typing import Any

from pathfinder.memory.store import Store
from pathfinder.tools.case_search import rank_cases

NAMESPACE = "staff_decisions"


def ns(item: str) -> str:
    return f"{NAMESPACE}/{item}"


class CaseMemory:
    def __init__(self, store: Store) -> None:
        self.store = store

    def put(self, item: str, defect_code: str, summary: str, decision: str) -> None:
        self.store.put_case(ns(item), item, defect_code, summary, decision)

    def all(self) -> list[dict[str, Any]]:
        return [
            {"item": c["item"], "defect_code": c["defect_code"], "summary": c["summary"], "decision": c["decision"]}
            for c in self.store.cases()
            if c["namespace"].startswith(NAMESPACE)
        ]

    def search(self, query: str, item: str = "", defect: str = "") -> list[dict[str, Any]]:
        return rank_cases(self.all(), query, item, defect)
