"""테스트 공통: 실제 LLM을 부르는 칸 가림 분류는 끈다(가짜 라우터로 판정 에이전트만 시험)."""

import pytest


@pytest.fixture(autouse=True)
def _no_blind_classify(monkeypatch):
    monkeypatch.setenv("PF_BLIND", "0")
