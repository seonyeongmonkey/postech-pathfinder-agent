"""학생 보완 요청서·담당자 요약의 템플릿 버전 (M4). M5 에서 LLM Reporter + 평가자 루프로 바꾼다.

숫자는 모두 Decision(시스템 계산)에서 온다.
"""

from __future__ import annotations

from pathfinder.domain.models import Claim, Decision


def student_notice(claim: Claim, d: Decision) -> str:
    """학생에게 보내는 정산 결과·보완 요청 메일 초안."""
    by_no = {l.line_no: l for l in claim.lines}
    out = [f"[Pathfinder 바우처 정산 안내] 신청 {claim.claim_id}", ""]
    if d.verdict == "승인":
        out.append(f"제출하신 정산 신청이 승인되었습니다. 정산 금액은 {d.total:,}원입니다.")
        return "\n".join(out)
    if d.verdict == "담당자확인":
        out.append("제출하신 정산 신청 중 규칙으로 정할 수 없는 항목이 있어 담당자가 확인한 뒤 다시 안내드리겠습니다.")
    else:
        out.append("제출하신 정산 신청에 아래와 같이 보완이 필요합니다. 확인 후 다시 제출해 주시기 바랍니다.")
    out.append("")
    for j in d.lines:
        if j.defect_code:
            line = by_no[j.line_no]
            out.append(f"- {j.line_no}번 {line.item} ({line.detail}): {j.message}")
    for m in d.claim_level_messages:
        out.append(f"- {m}")
    out += ["", f"현재 기준 정산 가능 금액은 {d.total:,}원입니다(신청 {sum(l.claimed_krw for l in claim.lines):,}원).",
            "문의 사항이 있으시면 학생지원팀으로 연락해 주시기 바랍니다."]
    return "\n".join(out)


def staff_summary(claim: Claim, d: Decision, verifications: list[dict] | None = None) -> str:
    """담당자용 판정 초안 요약."""
    by_no = {l.line_no: l for l in claim.lines}
    claimed = sum(l.claimed_krw for l in claim.lines)
    out = [
        f"신청 {claim.claim_id} | 판정 초안: {d.verdict} | 신청 {claimed:,}원 → 인정 {d.total:,}원",
        f"요약: {d.summary}" if d.summary else "",
    ]
    for j in d.lines:
        line = by_no[j.line_no]
        code = f"{j.defect_code}({', '.join(j.clause_ids)})" if j.defect_code else "정상"
        out.append(
            f"  #{j.line_no} [{line.item}→{j.category}] {line.detail}: 신청 {line.claimed_krw:,} / 인정 "
            f"{d.allowed_krw[j.line_no]:,} | {code} | 근거: {j.rationale}"
        )
    if d.claim_level_defects:
        out.append(f"  신청건 단위 결함: {', '.join(d.claim_level_defects)} — {' / '.join(d.claim_level_messages)}")
    if verifications:
        v = verifications[-1]
        out.append(
            f"검증: {len(verifications)}회, 마지막 점수 {v['score']:.3f} (코드 {v['code_score']:.3f}), "
            f"{'통과' if v['passed'] else '실패'}"
        )
    return "\n".join(x for x in out if x)
