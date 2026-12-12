"""재제출 재점검: 지난번 지적사항이 이번 제출에서 고쳐졌는지 코드로 비교한다.

항목 번호는 재제출 때 바뀔 수 있어 (영수증 번호, 내역)으로 맞춘다.
"""

from __future__ import annotations

from pathfinder.domain.models import Claim, Decision


def _key(line) -> tuple[str, str]:
    return (line.receipt_no or "", line.detail)


def resubmission_diff(prev_claim: Claim, prev: Decision, new_claim: Claim, new: Decision) -> list[dict]:
    """지난번 결함마다 {item, before, status(해결·삭제됨·미해결), now}."""
    new_by_key = {_key(l): l for l in new_claim.lines}
    new_j = {j.line_no: j for j in new.lines}
    prev_by_no = {l.line_no: l for l in prev_claim.lines}
    out = []
    for j in prev.lines:
        if not j.defect_code:
            continue
        old = prev_by_no[j.line_no]
        cur = new_by_key.get(_key(old))
        if cur is None:
            status, now = "삭제됨", ""
        else:
            now = new_j[cur.line_no].defect_code
            status = "미해결" if now == j.defect_code else "해결"
        out.append({"item": f"{old.item} {old.detail}", "before": j.defect_code, "status": status, "now": now})
    for code, msg in zip(prev.claim_level_defects, prev.claim_level_messages or [""] * len(prev.claim_level_defects)):
        status = "미해결" if code in new.claim_level_defects else "해결"
        out.append({"item": f"신청건 단위: {msg}", "before": code, "status": status, "now": code if status == "미해결" else ""})
    return out
