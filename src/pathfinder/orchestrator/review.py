"""lec06_02 HITL tool_result 패턴: 담당자 검토 payload 와 응답 적용.

payload(판정 초안·근거·계산 내역)를 담당자에게 보여 주고, 담당자 응답으로 덮어써서 재개한다.
응답: {"action": "approve"|"edit"|"reject", "verdict", "comment", "line_overrides": [...]}
- approve: 초안 그대로. 초안이 담당자확인이면 verdict(승인·정정요청)를 함께 준다.
- edit: line_overrides(항목별 분류·결함 코드·안내 문구)를 반영해 시스템이 금액·판정을 다시 계산한다.
        verdict 를 주면 그 판정으로 확정한다.
- reject: 초안을 쓰지 않고 담당자가 판정(verdict)을 직접 정한다. 금액은 담당자가 따로 처리한다.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from pathfinder.domain.decision import compute_allowed
from pathfinder.domain.models import Category, Claim, Decision, DefectCode, LineCalc, Verdict


class LineOverride(BaseModel):
    line_no: int
    category: Category | None = None
    defect_code: DefectCode | None = None
    message: str | None = None


class StaffResponse(BaseModel):
    action: Literal["approve", "edit", "reject"]
    verdict: Verdict | None = None
    comment: str = ""
    line_overrides: list[LineOverride] = Field(default_factory=list)
    mail_body: str | None = None      # 초안 그대로 승인하면서 메일 본문만 고칠 때

    @model_validator(mode="after")
    def _check(self) -> "StaffResponse":
        if self.action == "reject" and not self.verdict:
            raise ValueError("reject 에는 담당자 판정(verdict)이 필요합니다.")
        if self.action == "edit" and not self.line_overrides and not self.verdict:
            raise ValueError("edit 에는 line_overrides 또는 verdict 가 필요합니다.")
        if self.verdict == "담당자확인":
            raise ValueError("담당자 최종 판정은 승인 또는 정정요청이어야 합니다.")
        return self


class MailResponse(BaseModel):
    """학생 메일 발송 승인: send(초안 그대로), edit(body 로 고쳐서), cancel(보내지 않음)."""

    action: Literal["send", "edit", "cancel"]
    body: str | None = None
    comment: str = ""

    @model_validator(mode="after")
    def _check(self) -> "MailResponse":
        if self.action == "edit" and not (self.body or "").strip():
            raise ValueError("edit 에는 고친 메일 본문(body)이 필요합니다.")
        return self


def review_payload(claim: Claim, calcs: dict[int, LineCalc], draft: Decision, verifications: list[dict],
                   escalated: bool, mail_draft: dict | None, staff_report: str, prior_receipts: list[dict],
                   resubmission: list[dict] | None = None) -> dict:
    by_no = {l.line_no: l for l in claim.lines}
    reason = (
        "검증을 통과하지 못해 담당자확인으로 넘어온 건입니다." if escalated
        else "규칙이 정해지지 않은 항목(D6)이 있어 담당자확인이 필요합니다." if draft.verdict == "담당자확인"
        else "최종 환급액 확정이 필요합니다. 확정하시면 학생에게 완료 안내 메일이 발송함에 들어갑니다." if draft.verdict == "승인"
        else "정정요청 메일을 보내기 전에 승인이 필요합니다."
    )
    return {
        "claim_id": claim.claim_id,
        "reason": reason,
        "draft_verdict": draft.verdict,
        "draft_total": draft.total,
        "claimed_total": sum(l.claimed_krw for l in claim.lines),
        "lines": [
            {
                "line_no": j.line_no, "item": by_no[j.line_no].item, "detail": by_no[j.line_no].detail,
                "claimed_krw": by_no[j.line_no].claimed_krw, "allowed_krw": draft.allowed_krw[j.line_no],
                "category": j.category, "defect_code": j.defect_code, "clause_ids": j.clause_ids,
                "message": j.message, "rationale": j.rationale,
                "calc": calcs[j.line_no].model_dump(mode="json", exclude_none=True),
            }
            for j in draft.lines
        ],
        "claim_level_defects": draft.claim_level_defects,
        "verifications": [{k: v[k] for k in ("score", "code_score", "hard_fail", "passed")} for v in verifications],
        "category_flags": (verifications[-1].get("category_flags") or []) if verifications else [],
        "prior_receipts": prior_receipts,
        "resubmission": resubmission or [],
        "staff_report": staff_report,
        "mail_draft": mail_draft,   # 초안 그대로 approve 하면 이 메일이 발송함에 들어간다 (담당자확인 건은 결정 후 작성)
        "expected_response": {"action": "approve|edit|reject", "verdict": "승인|정정요청 (선택)",
                              "comment": "", "line_overrides": [{"line_no": 0, "category": "", "defect_code": ""}],
                              "mail_body": "(선택) 메일 본문을 고쳐서 승인"},
    }


def apply_staff_response(claim: Claim, calcs: dict[int, LineCalc], draft: Decision, resp: StaffResponse) -> Decision:
    if resp.action == "reject":
        return draft.model_copy(update={"verdict": resp.verdict, "summary": f"[담당자 반려·직접 판정] {resp.comment}"})
    lines = [j.model_copy() for j in draft.lines]
    if resp.action == "edit" and resp.line_overrides:
        by_no = {j.line_no: j for j in lines}
        for o in resp.line_overrides:
            if o.line_no not in by_no:
                raise ValueError(f"없는 항목 번호 {o.line_no}")
            j = by_no[o.line_no]
            if o.category is not None:
                j.category = o.category
            if o.defect_code is not None:
                j.defect_code = o.defect_code
                if not o.defect_code:
                    j.clause_ids, j.message = [], ""
            if o.message is not None:
                j.message = o.message
            j.rationale = f"[담당자 수정] {resp.comment}".strip()
    # 담당자가 판정만 주고 D6 항목을 따로 고치지 않은 경우: 승인이면 계산 금액대로 인정, 정정요청이면 담당자 의견을 안내로
    overridden = {o.line_no for o in resp.line_overrides if o.defect_code is not None}
    for j in lines:
        if j.defect_code == "D6" and j.line_no not in overridden and resp.verdict:
            if resp.verdict == "승인":
                j.defect_code, j.clause_ids, j.message = "", [], ""
            elif resp.comment:
                j.message = resp.comment
            j.rationale = f"[담당자 결정: {resp.verdict}] {resp.comment}".strip()
    final = compute_allowed(claim, calcs, lines, summary=f"[담당자 {resp.action}] {resp.comment}".strip())
    if resp.verdict:
        final = final.model_copy(update={"verdict": resp.verdict})
    elif final.verdict == "담당자확인":
        raise ValueError("D6 항목이 남아 있습니다. line_overrides 로 정하거나 verdict 를 주세요.")
    return final
