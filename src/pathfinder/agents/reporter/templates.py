"""리포트 템플릿 (M4~M5): 학생 메일 초안, 담당자 요약·최종 환급 보고, 계획서 심사 요약.

숫자는 모두 코드 계산(Decision, LineCalc, PlanCalc)에서 온다. 항목별 안내 문장은 판정·심사 에이전트(LLM)가 쓴 것을 쓴다.
메일은 초안이며, 담당자가 승인해야 발송함(outbox)에 들어간다.
M5 후반에 문장 다듬기를 LLM Reporter + 평가자 루프로 바꾼다(숫자는 그대로 이 함수들이 만든다).
"""

from __future__ import annotations

from pydantic import BaseModel

from pathfinder.agents.plan_checker.schemas import PlanReview
from pathfinder.domain.models import Claim, Decision, LineCalc, Plan, PlanCalc

SIGN = ["", "문의 사항이 있으시면 학생지원팀으로 연락해 주시기 바랍니다.", "학생지원팀 드림"]


class Mail(BaseModel):
    kind: str          # plan_correction | correction | completion
    to_name: str
    subject: str
    body: str


def _claimed(claim: Claim) -> int:
    return sum(l.claimed_krw for l in claim.lines)


# ── 정산 단계: 학생 메일 ─────────────────────────────────────
def _calc_note(code: str, c: LineCalc | None, allowed: int) -> str:
    """결함 안내에 붙일 코드 계산 숫자 (LLM 문장에 숫자가 빠져도 학생이 무엇을 고칠지 알 수 있게)."""
    if c is None:
        return ""
    if code == "D2" and c.nights_total:
        return (f" (인정 범위 체크인 {c.lodging_ok_from} ~ 체크아웃 {c.lodging_ok_to}, {c.nights_total}박 중 {c.nights_ok}박 인정, "
                f"인정 금액 {allowed:,}원)")
    if code == "D4" and c.correct_krw is not None:
        return f" (결제일 기준 {c.fx_date} 매매기준율 {c.fx_rate}로 계산한 금액 {c.correct_krw:,}원)"
    return ""


def correction_mail(claim: Claim, d: Decision, resubmission: list[dict] | None = None,
                    calcs: dict[int, LineCalc] | None = None) -> Mail:
    """정정요청 메일 초안. 재제출 건이면 지난번 지적사항 처리 결과를 앞에 둔다."""
    by_no = {l.line_no: l for l in claim.lines}
    out = ["안녕하세요, 학생지원팀입니다.", "",
           f"제출하신 Pathfinder 바우처 정산 신청({claim.claim_id})을 확인했습니다."]
    if resubmission:
        fixed = [r for r in resubmission if r["status"] != "미해결"]
        out += ["", f"지난번 안내드린 {len(resubmission)}건 중 {len(fixed)}건은 반영해 주셨습니다."]
    out += ["아래 내용을 보완해 다시 제출해 주시기 바랍니다.", ""]
    for j in d.lines:
        if j.defect_code:
            line = by_no[j.line_no]
            note = _calc_note(j.defect_code, (calcs or {}).get(j.line_no), d.allowed_krw[j.line_no])
            out.append(f"- {j.line_no}번 {line.item}({line.detail}, {line.claimed_krw:,}원): {j.message}{note}")
    for m in d.claim_level_messages:
        out.append(f"- {m}")
    out += ["", f"지금 서류 기준으로 정산 가능한 금액은 {d.total:,}원입니다(신청 {_claimed(claim):,}원)."] + SIGN
    return Mail(kind="correction", to_name=f"{claim.claim_id} 신청자",
                subject=f"[Pathfinder 바우처] 정산 신청 보완 요청 ({claim.claim_id})", body="\n".join(out))


def completion_mail(claim: Claim, d: Decision) -> Mail:
    """정산 확정 후 완료 안내와 입금 예정 금액."""
    by_no = {l.line_no: l for l in claim.lines}
    out = ["안녕하세요, 학생지원팀입니다.", "",
           f"제출하신 Pathfinder 바우처 정산 신청({claim.claim_id})의 검토가 모두 끝났습니다.",
           f"환급 금액은 {d.total:,}원이며, 정해진 지급 일정에 따라 등록된 계좌로 입금될 예정입니다.", "",
           "항목별 정산 금액"]
    for j in d.lines:
        line = by_no[j.line_no]
        out.append(f"- {line.detail}: {d.allowed_krw[j.line_no]:,}원")
    if d.total < d.subtotal:
        out.append(f"- 1회 지원 한도 적용: {d.subtotal:,}원 → {d.total:,}원")
    if d.total != _claimed(claim):
        out += ["", f"신청하신 {_claimed(claim):,}원과 차이가 나는 부분은 담당자 확인 결과에 따른 것입니다."]
    out += SIGN
    return Mail(kind="completion", to_name=f"{claim.claim_id} 신청자",
                subject=f"[Pathfinder 바우처] 정산 완료 및 입금 예정 안내 ({claim.claim_id})", body="\n".join(out))


def mail_for(claim: Claim, d: Decision, resubmission: list[dict] | None = None,
             calcs: dict[int, LineCalc] | None = None) -> Mail:
    return completion_mail(claim, d) if d.verdict == "승인" else correction_mail(claim, d, resubmission, calcs)


# ── 정산 단계: 담당자용 ──────────────────────────────────────
def staff_summary(claim: Claim, d: Decision, verifications: list[dict] | None = None) -> str:
    """담당자용 판정 초안 요약 (정정요청·담당자확인)."""
    by_no = {l.line_no: l for l in claim.lines}
    out = [
        f"신청 {claim.claim_id} | 판정 초안: {d.verdict} | 신청 {_claimed(claim):,}원 → 인정 {d.total:,}원",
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
        out.append(f"검증: {len(verifications)}회, 마지막 점수 {v['score']:.3f} (코드 {v['code_score']:.3f}), "
                   f"{'통과' if v['passed'] else '실패'}")
        for f in v.get("category_flags") or []:
            out.append(f"  분류 확인 필요: {f}")
    return "\n".join(x for x in out if x)


def staff_final_report(claim: Claim, calcs: dict[int, LineCalc], d: Decision) -> str:
    """최종 환급 보고: 어떤 내역에 얼마를 썼고, 증빙이 어떤지, 원 단위로 얼마를 환급할지."""
    out = [f"최종 환급 보고 | 신청 {claim.claim_id} | {claim.title or ''}",
           f"학회 {claim.event_start}~{claim.event_end}, {claim.country} {claim.city} | 출국 {claim.depart} 귀국 {claim.return_}", ""]
    for line in claim.lines:
        c, j = calcs[line.line_no], next(x for x in d.lines if x.line_no == line.line_no)
        pay = f"{line.amount_foreign:,} {line.currency}" if line.currency != "KRW" else f"{line.claimed_krw:,}원"
        fx = ""
        if line.currency != "KRW" and c.fx_rate is not None:
            unit = f"{c.fx_unit}{line.currency}" if c.fx_unit != 1 else line.currency
            fx = f" × {c.fx_rate} 원/{unit} ({c.fx_date} 매매기준율) = {c.correct_krw:,}원"
        lodging = ""
        if c.nights_total and c.nights_ok is not None and c.nights_ok < c.nights_total:
            lodging = f" | 숙박 {c.nights_total}박 중 인정 {c.nights_ok}박 → 비례 {c.prorated_krw:,}원"
        status = f"결함 {j.defect_code}" if j.defect_code else "정상"
        out.append(f"#{line.line_no} {j.category} | {line.detail} | 결제 {line.pay_date} {pay}{fx}{lodging}")
        out.append(f"    신청 {line.claimed_krw:,}원 → 인정 {d.allowed_krw[line.line_no]:,}원 | "
                   f"증빙 {'있음' if line.has_evidence else '없음'} | 영수증 {line.receipt_no} | {status}")
    out += ["", f"인정 소계 {d.subtotal:,}원"]
    if d.total < d.subtotal:
        out.append(f"1회 한도 적용 → {d.total:,}원")
    out.append(f"최종 환급액: {d.total:,}원 (신청 {_claimed(claim):,}원)")
    return "\n".join(out)


# ── 계획서 단계 ──────────────────────────────────────────────
def plan_staff_brief(plan: Plan, calc: PlanCalc, review: PlanReview | None, flags: list[str]) -> str:
    c = calc.conference
    where = " ".join(x for x in (c.country, c.city) if x)
    conf = (f"{c.name} | 분야 {c.field or '-'} | {where} {c.start}~{c.end} | 출처 {c.source}"
            if c.found else f"확인하지 못함{f' ({c.source})' if c.source else ''}")
    out = [f"계획서 {plan.plan_id} | {plan.student_name}, {plan.department} {plan.year or '-'}학년",
           f"요약: {review.summary}" if review else "",
           f"학회 조회: {conf}",
           f"일정: 출국 {plan.depart} ~ 귀국 {plan.return_} ({calc.trip_days}일), 학회 {plan.event_start}~{plan.event_end}",
           f"전공 관련성(참고): {review.major_fit} — {review.major_fit_reason}" if review else "",
           f"소요예산 합계 {calc.budget_total:,}원 ({'한도 초과' if calc.over_limit else '한도 이내'})",
           "확인할 점:"] + [f"  - {f}" for f in flags or ["없음"]]
    return "\n".join(x for x in out if x)


def plan_correction_mail(plan: Plan, calc: PlanCalc, review: PlanReview | None) -> Mail:
    by_no = {r.row_no: r for r in plan.budget}
    rows = calc.unsupported_rows
    removed = sum(by_no[r.row_no].amount_krw for r in rows)
    out = ["안녕하세요, 학생지원팀입니다.", "",
           f"제출하신 활동계획서({plan.title})가 승인되었습니다.",
           "다만 소요예산에 Pathfinder 바우처가 지원하지 않는 항목이 있어 안내드립니다.", ""]
    for r in rows:
        b = by_no[r.row_no]
        msg = (review.row_messages.get(r.row_no) if review else None) or \
            f"{r.category}는 Pathfinder 바우처 지원 항목이 아닙니다(PF-R1)."
        out.append(f"- {b.item} '{b.detail}' {b.amount_krw:,}원: {msg}")
    out += ["",
            f"이 항목({removed:,}원)을 뺀 지원 대상 예산은 {calc.budget_total - removed:,}원입니다.",
            "활동 후 정산 때 이 항목은 신청하지 않으셔도 됩니다. 지원 항목은 참가비, 항공료, 숙박비, 보험료, 국내 교통비입니다.",
            "숙박비는 학회 시작 전날 밤부터 마지막 날 밤까지만 지원됩니다."] + SIGN
    return Mail(kind="plan_correction", to_name=plan.student_name,
                subject=f"[Pathfinder 바우처] 활동계획서 승인 및 소요예산 안내 ({plan.plan_id})", body="\n".join(out))


# M4 호환: 이전 이름
def student_notice(claim: Claim, d: Decision) -> str:
    return mail_for(claim, d).body
