"""자유 서술 평가 세트 설계 확인: 바꾼 줄은 모두 규칙이 틀려야 하고, 정답은 규칙 엔진으로 계산된다."""

from eval.freetext_set import VARIANTS, build_freetext_set, rule_blind_spots


def test_freetext_set_is_rule_blind():
    ts = build_freetext_set()
    assert len(ts.claims) == len(VARIANTS) == 25
    assert rule_blind_spots(ts) == []
    verdicts = [g.verdict for g in ts.gold_claims.values()]
    assert verdicts.count("승인") == 12 and verdicts.count("정정요청") == 13
    for vid, _, kind, edits, _ in VARIANTS:
        g = ts.gold_claims[vid]
        assert (g.verdict == "승인") == (kind == "A")
        for e in edits:
            gl = ts.gold_lines[(vid, e.line_no)]
            assert gl.category == e.gold
            assert (gl.defect_code == "D1") == (e.gold in ("식비", "현지교통비", "비자수수료", "기타"))
