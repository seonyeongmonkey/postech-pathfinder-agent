"""rules 모드 100건 정답 비교. 정답 수식과 같은 규칙이므로 기본 60건 불일치는 코드 버그로 본다."""

import pytest

from eval.run_eval import run_rules
from pathfinder.settings import TESTSET_100

pytestmark = pytest.mark.skipif(not TESTSET_100.exists(), reason="테스트셋 xlsx 없음")


def _check(rows):
    for r in rows:
        assert r.decision.verdict == r.gold.verdict, r.claim_id
        assert r.decision.total == r.gold.total, r.claim_id
        assert r.decision.defect_codes() == r.gold.defect_set, r.claim_id


def test_basic_60_full_match():
    rows, mismatches = run_rules("basic", strict=False)
    assert len(rows) == 60
    _check(rows)
    assert mismatches == []


def test_all_100_with_detail_keywords():
    rows, mismatches = run_rules("all", strict=False)
    assert len(rows) == 100
    _check(rows)
    assert mismatches == []


def test_strict_basic_60_still_full_match():
    """기본 60건은 칸 이름과 내역이 일치하므로 PRD 키워드만으로도 맞아야 한다."""
    rows, _ = run_rules("basic", strict=True)
    _check(rows)
