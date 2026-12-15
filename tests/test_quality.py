"""품질 관리 화면 계산부(파레토, p-chart, 운영 시뮬레이션)와 사전 점검 상한 측정의 수정 규칙."""

from pathfinder.ui import quality as q


def test_pareto_and_vital_few():
    rows = q.pareto({"D1": 50, "D2": 30, "D3": 15, "D4": 5, "D5": 0})
    assert [r["code"] for r in rows] == ["D1", "D2", "D3", "D4"]
    assert rows[1]["cum"] == 0.8 and rows[-1]["cum"] == 1.0
    assert [r["code"] for r in q.vital_few(rows)] == ["D1", "D2"]


def test_p_chart_limits_and_signals():
    pts = [q.PPoint(f"w{i}", 20, 12) for i in range(12)]                      # 기준 60%
    pts += [q.PPoint("hi", 20, 20, "이후"), q.PPoint("lo", 20, 4, "이후")]
    pts += [q.PPoint(f"a{i}", 20, 10, "이후") for i in range(8)]              # 한계 안이지만 8주 연속 아래
    pc = q.p_chart(pts)
    assert abs(pc.pbar - 0.6) < 1e-9
    sd = (0.6 * 0.4 / 20) ** 0.5
    assert abs(pts[0].ucl - (0.6 + 3 * sd)) < 1e-9 and abs(pts[0].lcl - (0.6 - 3 * sd)) < 1e-9
    assert pts[12].signal.startswith("상한 초과") and pts[13].signal.startswith("하한 미만")
    assert not pts[0].signal and not pts[19].signal
    assert "연속" in pts[20].signal      # lo 포함 8번째 점


def test_p_chart_variable_n_narrows_limits():
    pc = q.p_chart([q.PPoint("a", 10, 5), q.PPoint("b", 40, 20)])
    assert pc.points[0].ucl > pc.points[1].ucl


def test_weekly_points_groups_by_iso_week():
    pts = q.weekly_points([("2027-03-01T09:00:00", True), ("2027-03-03T09:00:00", False),
                           ("2027-03-09T09:00:00", True), ("bad", True)])
    assert [(p.label, p.n, p.defective) for p in pts] == [("2027-W09", 2, 1), ("2027-W10", 1, 1)]


def test_simulation_reduces_rework_and_keeps_d6():
    claims = [("승인", [])] * 3 + [("정정요청", ["D1"])] * 5 + [("담당자확인", ["D6"])] * 2
    pts, before, after = q.simulate_operation(claims, adoption=1.0, detect=1.0, fix=1.0)
    base = [p for p in pts if p.phase == "기준"]
    post = [p for p in pts if p.phase == "이후"]
    assert sum(p.defective for p in post) / sum(p.n for p in post) < sum(p.defective for p in base) / sum(p.n for p in base)
    assert "D1" not in after and after.get("D6", 0) > 0      # 모두 고쳐도 규칙 미정은 남는다
    assert q.simulate_operation(claims) == q.simulate_operation(claims)   # 시드 고정


def test_precheck_fix_rules():
    from eval.precheck import apply_fixes
    from pathfinder.domain.rules import load_rules
    from pathfinder.parsers.testset import load_testset

    ts = load_testset()
    c = next(x for x in ts.claims if x.claim_id == "PF-025")     # 식비 두 줄 D1
    gold = [{"line_no": l.line_no, "defect_code": ts.gold_lines[(c.claim_id, l.line_no)].defect_code} for l in c.lines]
    fixed, lost = apply_fixes(ts, c, {"lines": gold, "claim_level_defects": []}, load_rules())
    assert len(fixed.lines) == len(c.lines) - 2 and lost == 0
