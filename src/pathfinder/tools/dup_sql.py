"""P4 Ch02 SQL 도구 패턴: 같은 학생·같은 영수증 번호의 과거 청구를 SQL로 조회 (신청 간 중복 확장 대비).

신청 안의 중복(PF-R6, D5)은 checks.duplicate_receipts 가 판정에 쓴다. 이 도구는 다른 신청에서 이미
청구한 영수증을 찾아 접수 단계에서 담당자에게 알리는 용도다(판정 규칙에는 아직 넣지 않았다).
"""

from __future__ import annotations

from pathfinder.domain.models import Claim
from pathfinder.memory.store import Store


def prior_claims_for_receipts(store: Store, claim: Claim, student_key: str | None) -> list[dict]:
    if not student_key:
        return []
    out: list[dict] = []
    for line in claim.lines:
        out += [
            {**r, "current_line_no": line.line_no}
            for r in store.query(
                "SELECT receipt_no, claim_id, line_no FROM receipts_index"
                " WHERE receipt_no=? AND student_key=? AND claim_id<>?",
                (line.receipt_no, student_key, claim.claim_id),
            )
        ]
    return out


def index_claim(store: Store, claim: Claim, student_key: str | None) -> None:
    store.index_receipts(claim.claim_id, student_key, [(l.receipt_no, l.line_no) for l in claim.lines])
