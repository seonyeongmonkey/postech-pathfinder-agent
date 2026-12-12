"""lec04_02 도구 패턴(fetch·search): 학회 웹 검색.

ddgs(DuckDuckGo) 를 쓴다. API 키가 필요 없다. 검색어로는 학회 이름만 보낸다(학생 정보는 보내지 않는다).
PF_WEB_SEARCH=0 이면 끈다. 패키지가 없거나 네트워크 오류면 빈 결과를 돌려준다.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)


def web_search_enabled() -> bool:
    return os.getenv("PF_WEB_SEARCH", "1") not in ("0", "false", "False", "")


def search_web(query: str, max_results: int = 5) -> list[dict]:
    """[{id, title, url, snippet}] — id 는 W1, W2, ..."""
    if not web_search_enabled():
        return []
    try:
        from ddgs import DDGS

        rows = DDGS().text(query, max_results=max_results) or []
    except Exception as e:  # noqa: BLE001
        logger.warning("웹 검색 실패: %s", e)
        return []
    return [{"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")} for r in rows]
