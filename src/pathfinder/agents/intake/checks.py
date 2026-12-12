"""접수 단계의 결정적 점검: 학생에게 물어봐야 할 빠진 정보를 찾는다.

판정(결함 코드)은 하지 않는다. 빠진 정보가 있으면 IntakeAgent 가 학생에게 선택지 질문을 만든다.
"""

from __future__ import annotations

from pydantic import BaseModel

from pathfinder.domain.models import Claim


class IntakeIssue(BaseModel):
    kind: str            # missing_evidence | missing_reason_doc | total_mismatch
    line_no: int | None
    text: str


def detect_intake_issues(claim: Claim, report_total: int | None = None) -> list[IntakeIssue]:
    issues: list[IntakeIssue] = []
    for line in claim.lines:
        if not line.has_evidence:
            issues.append(IntakeIssue(
                kind="missing_evidence", line_no=line.line_no,
                text=f"#{line.line_no} {line.item} '{line.detail}' ({line.claimed_krw:,}원)의 영수증·카드 내역이 없습니다.",
            ))
    if claim.schedule_changed and claim.reason_doc is False:
        issues.append(IntakeIssue(kind="missing_reason_doc", line_no=None,
                                  text="일정 변경이 있다고 했지만 사유서가 첨부되지 않았습니다."))
    if report_total is not None:
        receipts_total = sum(l.claimed_krw for l in claim.lines)
        if receipts_total != report_total:
            issues.append(IntakeIssue(
                kind="total_mismatch", line_no=None,
                text=f"활동보고서 소요비용 합계 {report_total:,}원과 영수증 파일 합계 {receipts_total:,}원이 다릅니다.",
            ))
    return issues
