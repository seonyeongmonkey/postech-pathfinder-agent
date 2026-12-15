from eval.loss import ClaimOutcome, LossParams, lead_time_days, summarize

P = LossParams(baseline_review_min=30, staff_correction_min=15, recovery_min=60, agent_assisted_review_min=10,
               queue_days=2, student_reply_days=3, staff_recheck_days=1)


def test_lead_time_counts_student_wait():
    assert lead_time_days(0, P) == 2
    assert lead_time_days(2, P) == 2 + 2 * (3 + 1)


def test_summary_counts_errors_and_corrections():
    outs = [
        ClaimOutcome("a", "승인", "승인"),
        ClaimOutcome("b", "정정요청", "정정요청"),
        ClaimOutcome("c", "정정요청", "승인"),                 # 잘못된 정정요청: 불필요한 왕복 1회
        ClaimOutcome("d", "승인", "정정요청", overpaid=50000),  # 잘못된 승인: 환수
        ClaimOutcome("e", "담당자확인", "정정요청"),
    ]
    s = summarize(outs, review_min=30, p=P)
    assert (s.corrections, s.false_approvals, s.false_corrections) == (3, 1, 1)
    assert s.staff_min == 5 * 30 + 3 * 15 + 60
    assert s.overpaid == 50000
    assert s.first_pass_yield == 2 / 5
    assert s.lead_time_days_mean == (2 + 6 + 6 + 2 + 6) / 5
