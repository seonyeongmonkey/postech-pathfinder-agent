"""lec02_04_streamlit 패턴: 학생지원팀 담당자 화면.

    streamlit run src/pathfinder/ui/app.py

대기열에서 건을 열어 판정 초안·근거·계산을 보고 승인·수정·반려하고, 학생 메일 발송을 승인한다.
'정산 접수'와 '계획서 접수'에서 테스트 데이터를 넣으면 실제 에이전트(LLM 포함)가 돌고 대기열에 올라온다.
버튼마다 오케스트레이터를 SQLite 에서 불러와 이어 간다(ui/service.py). 합성 데이터와 가상 환율만 쓴다.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
for p in (ROOT, ROOT / "src"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from pathfinder.parsers.plans import load_plans, plan_from_dict, plans_from_yaml_text  # noqa: E402
from pathfinder.parsers.receipts import (  # noqa: E402
    CLAIM_COLUMNS, LINE_COLUMNS, claim_to_rows, claims_from_upload,
)
from pathfinder.parsers.testset import claim_from_row, line_from_row  # noqa: E402
from pathfinder.ui import service as svc  # noqa: E402

st.set_page_config(page_title="Pathfinder 정산 담당자 화면", layout="wide")

PAGES = ["대기열", "정산 접수", "계획서 접수", "발송함", "품질 지표"]
CATEGORIES = ["참가비", "항공료", "숙박비", "보험료", "국내교통비", "식비", "현지교통비", "비자수수료", "기타"]
DEFECTS = ["", "D1", "D2", "D3", "D4", "D5", "D6"]
DEFECT_NAMES = {"D1": "미지원 항목", "D2": "개인 일정 숙박", "D3": "증빙 누락", "D4": "금액·환율 불일치",
                "D5": "중복·한도", "D6": "규칙 미정"}
WAIT_ORDER = ["담당자 검토", "계획서 심사", "메일 승인", "학생 답변", "완료"]

st.markdown("""<style>
.block-container{padding-top:1.6rem}
div[data-testid="stMetricValue"]{font-size:1.5rem}
.small{font-size:.86rem;color:#6b7280}
.pill{display:inline-block;padding:1px 9px;border-radius:999px;font-size:.8rem;font-weight:600;margin-right:4px}
.w-담당자검토,.w-계획서심사{background:#fde8ea;color:#b4141f}.w-메일승인{background:#fff1d6;color:#8a5a00}
.w-학생답변{background:#e6eefc;color:#1f4fa3}.w-완료{background:#e4f4ec;color:#1b6b43}
</style>""", unsafe_allow_html=True)


def pill(text: str) -> str:
    return f'<span class="pill w-{text.replace(" ", "")}">{text}</span>'


def won(v) -> str:
    return "-" if v is None else f"{int(v):,}원"


def clean(v):
    """data_editor 의 NaN·NaT·빈 문자열 → None."""
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return None if v == "" else v


def go(page: str, run_id: str | None = None) -> None:
    st.session_state["goto"] = page
    if run_id:
        st.session_state["sel"] = run_id
    st.rerun()


# ── 사이드바 ──────────────────────────────────────────────
if "goto" in st.session_state:
    st.session_state["page"] = st.session_state.pop("goto")
elif "page" not in st.session_state and st.query_params.get("page") in PAGES:
    st.session_state["page"] = st.query_params["page"]   # 주소로 바로 열기: ?page=품질 지표

runs = svc.list_runs()
waiting_n = sum(1 for r in runs if r.waiting in ("담당자 검토", "계획서 심사", "메일 승인"))
with st.sidebar:
    st.markdown("### Pathfinder 바우처\n**정산 담당자 화면**")
    page = st.radio("메뉴", PAGES, key="page", label_visibility="collapsed",
                    format_func=lambda p: f"{p}  ({waiting_n})" if p == "대기열" and waiting_n else p)
    st.divider()
    st.caption("합성 데이터와 가상 환율만 씁니다. 학생 메일은 실제로 보내지 않고 발송함에 기록합니다. "
               "최종 결정은 담당자가 합니다.")
    with st.expander("데모 기록 초기화"):
        st.caption("대기열, 발송함, 사례 메모리를 모두 비웁니다.")
        if st.button("초기화", type="secondary"):
            svc.reset()
            st.session_state.pop("sel", None)
            st.rerun()


# ── 공통: 신청건 머리 ─────────────────────────────────────
def claim_header(c: dict) -> None:
    kind = "국내" if c["domestic"] else "해외"
    st.markdown(f"#### {c['claim_id']} · {c.get('title') or ''}")
    reason = {True: "첨부", False: "누락", None: "해당 없음"}[c.get("reason_doc")]
    st.markdown(
        f'<div class="small">{kind} · {c["country"]} {c["city"]} · 학회 {c["event_start"]} ~ {c["event_end"]} · '
        f'출국 {c["depart"]} 귀국 {c["return_"]} · 일정 변경 {"있음" if c["schedule_changed"] else "없음"}'
        f'{" (사유서 " + reason + ")" if c["schedule_changed"] else ""}</div>', unsafe_allow_html=True)


def lines_table(payload_lines: list[dict], claim: dict) -> pd.DataFrame:
    by_no = {l["line_no"]: l for l in claim["lines"]}
    rows = []
    for l in payload_lines:
        src, c = by_no[l["line_no"]], l.get("calc") or {}
        pay = f"{float(src['amount_foreign']):,.0f} {src['currency']}" if src["currency"] != "KRW" else "원화"
        fx = (f"{c['fx_rate']} ({c['fx_date']})" if c.get("fx_rate") and src["currency"] != "KRW" else "")
        nights = f"{c['nights_ok']}/{c['nights_total']}박" if c.get("nights_total") else ""
        rows.append({
            "#": l["line_no"], "칸": src["item"], "내역": src["detail"], "결제일": src["pay_date"], "결제": pay,
            "환율(적용일)": fx, "계산 원화": c.get("correct_krw"), "신청 원화": src["claimed_krw"], "숙박": nights,
            "증빙": "Y" if src["has_evidence"] else "N", "분류": l["category"],
            "결함": l["defect_code"] or "정상", "조항": ", ".join(l.get("clause_ids") or []),
            "인정 원화": l["allowed_krw"], "근거": l.get("rationale") or "", "학생 안내": l.get("message") or "",
        })
    return pd.DataFrame(rows)


def show_lines(df: pd.DataFrame) -> None:
    def tint(row):
        bg = "" if row["결함"] == "정상" else ("background-color: #fff6e0" if row["결함"] == "D6"
                                              else "background-color: #fdecee")
        return [bg] * len(row)
    st.dataframe(df.style.apply(tint, axis=1).format({"계산 원화": "{:,.0f}", "신청 원화": "{:,.0f}",
                                                       "인정 원화": "{:,.0f}"}, na_rep=""),
                 hide_index=True, width="stretch",
                 column_config={"내역": st.column_config.TextColumn(width="medium"),
                                "근거": st.column_config.TextColumn(width="medium"),
                                "학생 안내": st.column_config.TextColumn(width="medium")})


# ── 정산: 담당자 검토 ─────────────────────────────────────
def view_staff_review(r: svc.RunView) -> None:
    p, c = r.payload, r.state["claim"]
    claim_header(c)
    st.info(p["reason"])
    v = (p.get("verifications") or [{}])[-1]
    m = st.columns(4)
    m[0].metric("판정 초안", p["draft_verdict"])
    m[1].metric("신청 총액", won(p["claimed_total"]))
    m[2].metric("인정 총액", won(p["draft_total"]), delta=f"{p['draft_total'] - p['claimed_total']:,}원",
                delta_color="off")
    if v:
        m[3].metric("검증", f"{'통과' if v.get('passed') else '실패'} · {v.get('score', 0):.2f}",
                    help=f"검증 {len(p['verifications'])}회. 점수 = 0.7×코드 검증 + 0.3×LLM 루브릭")
    for f in p.get("category_flags") or []:
        st.warning("분류 확인 필요 · " + f.replace(" 분류 확인 필요:", ":").replace("제출 ", "에이전트 ")
                   .replace("도구 계산 기준 ", "규칙(칸 이름·키워드) "))
    for pr in p.get("prior_receipts") or []:
        st.warning(f"다른 신청에서 이미 청구된 영수증: {pr}")
    if p.get("resubmission"):
        st.markdown("**재제출: 지난번 지적사항**")
        st.dataframe(pd.DataFrame([{"항목": x["item"], "지난 결함": x["before"], "처리": x["status"],
                                    "지금": x["now"] or "-"} for x in p["resubmission"]]),
                     hide_index=True, width="stretch")
    if p.get("claim_level_defects"):
        st.error("신청건 단위 결함: " + ", ".join(f"{d} {DEFECT_NAMES.get(d, '')}" for d in p["claim_level_defects"]))

    st.markdown("**항목별 판정** (분류·결함 코드·안내는 에이전트, 금액·환율·박수는 코드 계산)")
    show_lines(lines_table(p["lines"], c))
    with st.expander("담당자 보고서 원문" + (" (최종 환급 보고)" if p["draft_verdict"] == "승인" else "")):
        st.code(p["staff_report"], language=None)

    st.divider()
    left, right = st.columns([1.1, 1])
    with left:
        st.markdown("**학생 메일 초안**")
        md = p.get("mail_draft")
        if md:
            st.caption(f"받는 사람 {md['to_name']} · 제목 {md['subject']}")
            body = st.text_area("본문", md["body"], height=330, key=f"mail-{r.run_id}", label_visibility="collapsed")
        else:
            body = None
            st.caption("담당자확인 건은 담당자 결정 뒤에 메일을 씁니다.")
    with right:
        st.markdown("**담당자 결정**")
        actions = {"approve": "초안대로 확정", "edit": "항목 고쳐서 확정", "reject": "초안 반려, 직접 판정"}
        act = st.radio("결정", list(actions), format_func=actions.get, key=f"act-{r.run_id}",
                       label_visibility="collapsed")
        resp: dict = {"action": act}
        if act == "approve" and p["draft_verdict"] == "담당자확인":
            resp["verdict"] = st.radio("규칙이 없는 항목을 어떻게 볼까요?", ["승인", "정정요청"], horizontal=True,
                                       key=f"vd-{r.run_id}")
        if act == "reject":
            resp["verdict"] = st.radio("담당자 판정", ["승인", "정정요청"], horizontal=True, key=f"rv-{r.run_id}")
        if act == "edit":
            base = pd.DataFrame([{"#": l["line_no"], "내역": next(x["detail"] for x in c["lines"] if x["line_no"] == l["line_no"]),
                                  "분류": l["category"], "결함": l["defect_code"], "학생 안내": l.get("message") or ""}
                                 for l in p["lines"]])
            ed = st.data_editor(base, hide_index=True, width="stretch", key=f"ed-{r.run_id}",
                                disabled=["#", "내역"],
                                column_config={"분류": st.column_config.SelectboxColumn(options=CATEGORIES),
                                               "결함": st.column_config.SelectboxColumn(options=DEFECTS)})
            overrides = []
            for (_, a), (_, b) in zip(base.iterrows(), ed.iterrows()):
                o = {"line_no": int(a["#"])}
                if b["분류"] != a["분류"]:
                    o["category"] = b["분류"]
                if (b["결함"] or "") != (a["결함"] or ""):
                    o["defect_code"] = b["결함"] or ""
                if b["학생 안내"] != a["학생 안내"]:
                    o["message"] = b["학생 안내"]
                if len(o) > 1:
                    overrides.append(o)
            resp["line_overrides"] = overrides
            st.caption(f"고친 항목 {len(overrides)}개. 인정 금액과 판정은 코드가 다시 계산하고, 메일은 다시 써서 발송 승인을 받습니다.")
        resp["comment"] = st.text_input("메모 (사례 메모리에 남습니다)", key=f"cm-{r.run_id}")
        if act == "approve" and body is not None and md and body != md["body"]:
            resp["mail_body"] = body
        label = {"approve": "확정하고 메일 발송 승인" if md else "확정", "edit": "고친 내용으로 다시 계산",
                 "reject": "직접 판정으로 확정"}[act]
        if st.button(label, type="primary", key=f"go-{r.run_id}", width="stretch"):
            if act == "edit" and not resp["line_overrides"]:
                st.error("고친 항목이 없습니다.")
            else:
                with st.spinner("결정을 반영하고 있습니다…"):
                    try:
                        svc.resume(r.run_id, resp)
                    except Exception as e:  # noqa: BLE001
                        st.error(f"반영하지 못했습니다: {e}")
                        st.stop()
                st.rerun()


# ── 정산: 메일 발송 승인 ──────────────────────────────────
def view_mail(r: svc.RunView) -> None:
    p, c = r.payload, r.state["claim"]
    claim_header(c)
    st.info(p["reason"])
    m = st.columns(2)
    m[0].metric("최종 판정", p["final_verdict"])
    m[1].metric("인정 총액", won(p["final_total"]))
    md = p["mail_draft"]
    st.caption(f"받는 사람 {md['to_name']} · 제목 {md['subject']}")
    body = st.text_area("본문", md["body"], height=380, key=f"m2-{r.run_id}", label_visibility="collapsed")
    a, b = st.columns(2)
    if a.button("발송 승인" if body == md["body"] else "고친 본문으로 발송 승인", type="primary",
                width="stretch", key=f"send-{r.run_id}"):
        resp = {"action": "send"} if body == md["body"] else {"action": "edit", "body": body}
        with st.spinner("발송함에 넣고 있습니다…"):
            svc.resume(r.run_id, resp)
        st.rerun()
    if b.button("보내지 않음", width="stretch", key=f"cancel-{r.run_id}"):
        svc.resume(r.run_id, {"action": "cancel"})
        st.rerun()


# ── 정산: 접수 질문 (학생 쪽) ─────────────────────────────
def view_intake(r: svc.RunView) -> None:
    claim_header(r.state["claim"])
    st.info("서류에 빠진 정보가 있어 접수 에이전트가 학생에게 질문했습니다. 아래는 학생 화면을 흉내 낸 것입니다.")
    answers = []
    with st.container(border=True):
        st.markdown("**학생 화면 (시연용)**")
        for i, q in enumerate(r.payload.get("questions", [])):
            opts = [o["label"] for o in q["options"]] + ["기타 (직접 입력)"]
            pick = st.radio(q["question"], opts, key=f"q{i}-{r.run_id}",
                            captions=[o["description"] for o in q["options"]] + [""])
            if pick == "기타 (직접 입력)":
                pick = st.text_input("직접 입력", key=f"qt{i}-{r.run_id}") or "기타"
            answers.append(pick)
        if st.button("답변 제출", type="primary", key=f"ans-{r.run_id}"):
            with st.spinner("답변을 받아 점검을 이어 갑니다 (10초 안팎)…"):
                svc.resume(r.run_id, {"answers": answers})
            st.rerun()


# ── 정산: 완료 ────────────────────────────────────────────
def view_claim_done(r: svc.RunView) -> None:
    s, c = r.state, r.state["claim"]
    claim_header(c)
    f = s.get("final") or {}
    (st.success if f.get("verdict") == "승인" else st.warning)(s.get("status") or "완료")
    m = st.columns(4)
    m[0].metric("최종 판정", f.get("verdict", "-"))
    m[1].metric("신청 총액", won(sum(l["claimed_krw"] for l in c["lines"])))
    m[2].metric("인정 총액", won(f.get("total")))
    u = s.get("usage") or {}
    m[3].metric("LLM 비용", f"${u.get('cost_usd', 0):.4f}", help=f"LLM 호출 {u.get('llm_calls', 0)}회")
    lines = [{**j, "allowed_krw": f["allowed_krw"][str(j["line_no"])] if str(j["line_no"]) in f["allowed_krw"]
              else f["allowed_krw"].get(j["line_no"]), "calc": s["calcs"].get(str(j["line_no"]))}
             for j in f.get("lines", [])]
    show_lines(lines_table(lines, c))
    mails = [m for m in svc.outbox() if m["run_id"] == r.run_id]
    for mail in mails:
        with st.expander(f"발송함: {mail['subject']}", expanded=True):
            st.code(mail["body"], language=None)
    if not mails:
        st.caption("발송함에 들어간 메일이 없습니다.")
    with st.expander("처리 기록"):
        st.write("단계: " + " → ".join(s.get("phase_log") or []))
        st.write("판정 에이전트 도구 호출: " + " → ".join(s.get("judge_tool_trace") or []))
        st.write(f"제공한 과거 담당자 사례: {s.get('cases_offered', 0)}건")
        if s.get("intake_notes"):
            st.write(f"접수 메모: {s['intake_notes']}")
        st.code((s.get("report") or {}).get("staff_report", ""), language=None)

    if s.get("status") == "보완 대기" and r.run_id not in svc.superseded():
        st.divider()
        st.markdown("**재제출 받기**")
        st.caption("학생이 고쳐서 다시 낸 것처럼 항목을 고치거나 지운 뒤 다시 점검합니다. 지난번 지적사항이 해결됐는지 함께 보여 줍니다.")
        _, rows = claim_to_rows(claim_from_state(c))
        ed = st.data_editor(pd.DataFrame(rows).drop(columns=["신청ID"]), num_rows="dynamic", hide_index=True,
                            width="stretch", key=f"re-{r.run_id}")
        if st.button("재제출 점검 시작", type="primary", key=f"rego-{r.run_id}"):
            try:
                new = claim_from_editor(header_of(c), ed)
            except Exception as e:  # noqa: BLE001
                st.error(f"입력을 읽지 못했습니다: {e}")
                st.stop()
            with st.spinner("재제출을 점검하고 있습니다 (10~20초)…"):
                rid = svc.start_claim(new, previous_run_id=r.run_id)
            go("대기열", rid)


def claim_from_state(c: dict):
    from pathfinder.domain.models import Claim
    return Claim.model_validate(c)


def header_of(c: dict) -> dict:
    head, _ = claim_to_rows(claim_from_state(c))
    return head


def claim_from_editor(head: dict, df: pd.DataFrame):
    lines = []
    for i, (_, row) in enumerate(df.iterrows(), 1):
        r = {k: clean(row.get(k)) for k in LINE_COLUMNS if k != "신청ID"}
        if not r.get("내역") and not r.get("신청 항목"):
            continue
        r["신청ID"] = head["신청ID"]
        r["항목번호"] = int(r.get("항목번호") or i)
        r["영수증번호"] = r.get("영수증번호") or f"{head['신청ID']}-R{i}"
        r["통화"] = r.get("통화") or "KRW"
        r["결제 금액(결제 통화)"] = r.get("결제 금액(결제 통화)") or r.get("신청 원화금액(원)") or 0
        r["신청 원화금액(원)"] = int(float(r.get("신청 원화금액(원)") or 0))
        r["증빙 첨부"] = r.get("증빙 첨부") or "Y"
        lines.append(line_from_row(r))
    if not lines:
        raise ValueError("항목이 없습니다.")
    return claim_from_row(head, lines)


# ── 계획서 ────────────────────────────────────────────────
def view_plan(r: svc.RunView) -> None:
    s, p = r.state, r.state["plan"]
    st.markdown(f"#### {p['plan_id']} · {p['title']}")
    st.markdown(f'<div class="small">{p["student_name"]} · {p["department"]} {p.get("year") or ""}학년 · '
                f'{p["country"]} {p["city"]} · 학회 {p["event_start"]} ~ {p["event_end"]} · '
                f'출국 {p["depart"]} 귀국 {p["return_"]}</div>', unsafe_allow_html=True)
    calc = s["calc"]
    if r.waiting == "계획서 심사":
        pl = r.payload
        st.info(pl["reason"])
        m = st.columns(3)
        m[0].metric("소요예산 합계", won(calc["budget_total"]), delta="한도 초과" if calc["over_limit"] else None,
                    delta_color="inverse")
        m[1].metric("학회 확인", "확인됨" if calc["conference"]["found"] else "확인 못 함")
        m[2].metric("전공 관련성 (LLM 의견)", pl.get("major_fit") or "-")
    for f in s.get("flags") or []:
        st.warning(f)
    conf = calc["conference"]
    if conf.get("source"):
        st.caption(f"학회 조회 출처: {conf['source']}")
    by = {x["row_no"]: x for x in calc["rows"]}
    st.dataframe(pd.DataFrame([{"#": b["row_no"], "칸": b["item"], "내역": b["detail"], "금액": b["amount_krw"],
                                "분류": by[b["row_no"]]["category"],
                                "지원": "지원" if by[b["row_no"]]["supported"] else "미지원"} for b in p["budget"]]),
                 hide_index=True, width="stretch")
    with st.expander("담당자용 요약 원문", expanded=r.waiting == "계획서 심사"):
        st.code(r.payload.get("brief") if r.payload else "", language=None)

    if r.waiting != "계획서 심사":
        st.success(f"심사 결과: {s.get('decision')}")
        for mail in [m for m in svc.outbox() if m["run_id"] == r.run_id]:
            with st.expander(f"발송함: {mail['subject']}", expanded=True):
                st.code(mail["body"], language=None)
        return
    st.divider()
    left, right = st.columns([1.1, 1])
    md = r.payload.get("mail_draft_if_approved")
    with left:
        st.markdown("**승인하면 보낼 정정 메일 초안**")
        if md:
            body = st.text_area("본문", md["body"], height=300, key=f"pm-{r.run_id}", label_visibility="collapsed")
        else:
            body = None
            st.caption("미지원 예산 항목이 없어 정정 메일이 없습니다.")
    with right:
        st.markdown("**심사 결정**")
        labels = {"approve": "승인", "hold": "보류 (학생에게 확인)", "reject": "반려"}
        act = st.radio("결정", list(labels), format_func=labels.get, key=f"pa-{r.run_id}",
                       label_visibility="collapsed")
        comment = st.text_input("메모", key=f"pc-{r.run_id}")
        if st.button("결정 반영", type="primary", width="stretch", key=f"pgo-{r.run_id}"):
            resp = {"action": act, "comment": comment}
            if act == "approve" and md and body != md["body"]:
                resp["mail_body"] = body
            svc.resume(r.run_id, resp)
            st.rerun()


# ── 페이지: 대기열 ────────────────────────────────────────
def page_queue() -> None:
    st.subheader("대기열")
    if not runs:
        st.info("아직 접수된 건이 없습니다. 왼쪽 '정산 접수'나 '계획서 접수'에서 테스트 데이터를 넣어 보세요.")
        return
    left, right = st.columns([1, 2.6], gap="large")
    with left:
        groups = sorted(runs, key=lambda r: (WAIT_ORDER.index(r.waiting), r.started_at), reverse=False)
        cur = None
        for r in groups:
            if r.waiting != cur:
                cur = r.waiting
                n = sum(1 for x in runs if x.waiting == cur)
                st.markdown(f"{pill(cur)} <span class='small'>{n}건</span>", unsafe_allow_html=True)
            sel = st.session_state.get("sel") == r.run_id
            if st.button(f"{r.kind} {r.ref_id}\n\n{r.summary}", key=f"pick-{r.run_id}", width="stretch",
                         type="primary" if sel else "secondary"):
                st.session_state["sel"] = r.run_id
                st.rerun()
    with right:
        sel = st.session_state.get("sel")
        r = next((x for x in runs if x.run_id == sel), None) or next(
            (x for x in runs if x.waiting != "완료"), runs[0])
        st.markdown(pill(r.waiting) + f"<span class='small'>실행 {r.run_id} · 접수 {r.started_at}</span>",
                    unsafe_allow_html=True)
        if r.kind == "계획서":
            view_plan(r)
        elif r.waiting == "담당자 검토":
            view_staff_review(r)
        elif r.waiting == "메일 승인":
            view_mail(r)
        elif r.waiting == "학생 답변":
            view_intake(r)
        else:
            view_claim_done(r)


# ── 페이지: 정산 접수 ─────────────────────────────────────
@st.cache_data(show_spinner=False)
def example_claims() -> dict[str, tuple[str, dict, list[dict]]]:
    out = {}
    ts = svc.testset()
    for c in ts.claims:
        g = ts.gold_claims[c.claim_id]
        head, lines = claim_to_rows(c)
        out[c.claim_id] = (f"{c.claim_id} · 테스트셋 {g.set_name} · {g.design_memo or g.verdict}", head, lines)
    try:
        from eval.freetext_set import VARIANTS, build_freetext_set
        memo = {v[0]: v[4] for v in VARIANTS}
        for c in build_freetext_set(ts).claims:
            head, lines = claim_to_rows(c)
            out[c.claim_id] = (f"{c.claim_id} · 자유 서술 · {memo[c.claim_id]}", head, lines)
    except Exception:  # noqa: BLE001
        pass
    return out


def show_form_doc(doc) -> None:
    """파서가 읽은 표지와 표를 그대로 보여 준다 (담당자가 아래 칸에서 고칠 수 있음)."""
    h = doc.header
    st.markdown(f"**읽은 내용** · {'국내' if h.domestic else '국외' if h.domestic is False else '활동구분 미확인'} · "
                f"{h.title or '행사명 미확인'} · {h.start or '?'} ~ {h.end or '?'} · {h.country or '?'} {h.city or ''}")
    if doc.rows:
        st.dataframe(pd.DataFrame([{"칸": r.label, "산출내역": r.detail, "금액(원)": r.amount_krw} for r in doc.rows]),
                     hide_index=True, width="stretch")
    st.caption(f"표 합계 {won(doc.total_krw)}")
    for w in doc.warnings:
        st.warning(w)


IMG_EXT = (".jpg", ".jpeg", ".png")


def report_upload():
    from pathfinder.parsers.forms import parse_form, report_claim_head
    from pathfinder.parsers.receipts import read_upload

    a, b = st.columns(2)
    rep = a.file_uploader("활동보고서 (PDF 또는 HWP)", type=["pdf", "hwp"])
    recs = b.file_uploader("영수증 (사진 JPG·PNG 여러 장, 또는 xlsx/csv)", type=["jpg", "jpeg", "png", "xlsx", "csv"],
                           accept_multiple_files=True)
    st.caption("예시: data/samples/docs/활동보고서_PF-025.pdf + data/samples/receipts/PF-025/ 의 영수증 사진 6장. "
               "합계가 다른 예: 활동보고서_PF-016_합계다름.pdf + receipts/PF-016/ 사진")
    if rep is None:
        return None
    try:
        with st.spinner("보고서를 읽고 있습니다…"):
            doc = parse_form(rep.name, rep.getvalue(), "report")
    except Exception as e:  # noqa: BLE001
        st.error(f"보고서를 읽지 못했습니다: {e}")
        return None
    show_form_doc(doc)
    if not recs:
        st.info("영수증도 올려 주세요. 판정은 영수증(결제일·통화·금액)으로 합니다.")
        return None
    sheets = [f for f in recs if Path(f.name).suffix.lower() not in IMG_EXT]
    images = [f for f in recs if Path(f.name).suffix.lower() in IMG_EXT]
    claim_rows, rows = read_upload(sheets[0].name, sheets[0].getvalue()) if sheets else ([], [])
    cid = str((claim_rows[0].get("신청ID") if claim_rows else None) or (rows[0].get("신청ID") if rows else None)
              or Path(rep.name).stem.split("_")[-1][:20])
    if images:
        key = (cid, tuple((f.name, f.size) for f in images))
        cache = st.session_state.setdefault("receipt_cache", {})
        if key not in cache:
            with st.spinner(f"영수증 사진 {len(images)}장을 읽고 있습니다 (사진당 몇 초, 병렬)…"):
                cache[key] = svc.read_receipt_images([(f.name, f.getvalue()) for f in images], cid)
        img_rows, warns = cache[key]
        start = len(rows)
        for i, r in enumerate(img_rows, 1):
            rows.append({**r, "항목번호": start + i})
        st.markdown(f"**영수증 사진에서 읽은 값** ({len(img_rows)}장) · 원화는 결제일 환율로 코드가 계산했습니다. "
                    "'신청 항목' 칸은 사진에서 추정한 것이라, 학생이 POVIS에서 고른 칸으로 고쳐 주세요.")
        for w in warns:
            st.warning(w)
    head = report_claim_head(doc, cid)
    if claim_rows:  # 영수증 파일에 신청건 정보가 있으면 보고서에 없는 칸(일정 변경, 사유서)을 채운다
        for k, v in claim_rows[0].items():
            if head.get(k) in (None, "") or k in ("일정 변경", "사유서 첨부", "출발일", "복귀일"):
                head[k] = v
    rows = [r for r in rows if str(r.get("신청ID") or cid) == cid] or rows
    st.caption("출발일·복귀일은 보고서 양식에 칸이 없어, 영수증 파일에 없으면 학회 기간으로 채웠습니다.")
    return head, rows, doc.total_krw


def page_claim_intake() -> None:
    st.subheader("정산 접수")
    st.caption("보고서 소요비용 표와 영수증 파일이 들어온 상황입니다. 예시를 고르거나 파일을 올린 뒤, 내역을 직접 고쳐 볼 수 있습니다.")
    ex = example_claims()
    src = st.radio("가져오기", ["예시 신청건", "보고서 PDF·HWP + 영수증 파일", "파일 올리기 (xlsx/csv)"], horizontal=True)
    head, rows, report_total = None, None, None
    if src == "보고서 PDF·HWP + 영수증 파일":
        got = report_upload()
        if got is None:
            return
        head, rows, report_total = got
    elif src == "예시 신청건":
        keys = list(ex)
        default = keys.index("FT-13") if "FT-13" in keys else 0
        cid = st.selectbox("신청건", keys, index=default, format_func=lambda k: ex[k][0])
        _, head, rows = ex[cid]
    else:
        up = st.file_uploader("신청건·신청항목 시트가 있는 xlsx, 또는 영수증 행만 있는 xlsx/csv", type=["xlsx", "csv"])
        st.caption("예시 파일: data/samples/uploads/ 폴더")
        if up is None:
            return
        data = up.getvalue()
        try:
            claims = claims_from_upload(up.name, data)
        except ValueError as e:
            if "신청건 정보" not in str(e):
                st.error(str(e))
                return
            claims = None
        if claims:
            pick = st.selectbox("신청건", [c.claim_id for c in claims]) if len(claims) > 1 else claims[0].claim_id
            head, rows = claim_to_rows(next(c for c in claims if c.claim_id == pick))
        else:
            st.info("영수증 행만 있는 파일입니다. 아래에 신청건 정보를 넣어 주세요.")
            head = {k: None for k in CLAIM_COLUMNS}
            head.update({"신청ID": Path(up.name).stem[:20], "활동구분": "해외", "일정 변경": "N", "사유서 첨부": "-"})
            from pathfinder.parsers.receipts import read_upload
            rows = read_upload(up.name, data)[1]

    with st.form("claim-form"):
        st.markdown("**신청건 정보**")
        a, b, c3, d = st.columns(4)
        h = dict(head)
        h["신청ID"] = a.text_input("신청ID", h.get("신청ID") or "")
        h["활동구분"] = b.selectbox("활동구분", ["해외", "국내"], index=0 if h.get("활동구분") != "국내" else 1)
        h["국가"] = c3.text_input("국가", h.get("국가") or "")
        h["도시"] = d.text_input("도시", h.get("도시") or "")
        a, b, c3, d = st.columns(4)
        dv = lambda k, fb=date(2026, 11, 20): pd.to_datetime(h.get(k)).date() if h.get(k) else fb  # noqa: E731
        h["학회 시작일"] = a.date_input("학회 시작일", dv("학회 시작일"))
        h["학회 종료일"] = b.date_input("학회 종료일", dv("학회 종료일"))
        h["출발일"] = c3.date_input("출발일", dv("출발일"))
        h["복귀일"] = d.date_input("복귀일", dv("복귀일"))
        a, b, c3 = st.columns([2, 1, 1])
        h["활동명(가상)"] = a.text_input("활동명", h.get("활동명(가상)") or "")
        h["일정 변경"] = b.selectbox("일정 변경", ["N", "Y"], index=1 if h.get("일정 변경") == "Y" else 0)
        h["사유서 첨부"] = c3.selectbox("사유서 첨부", ["-", "Y", "N"],
                                       index=["-", "Y", "N"].index(h.get("사유서 첨부") or "-"))
        st.markdown("**영수증 항목** (내역을 바꾸거나 줄을 더해 보세요)")
        df = pd.DataFrame(rows).drop(columns=["신청ID"], errors="ignore")
        ed = st.data_editor(df, num_rows="dynamic", hide_index=True, width="stretch",
                            column_config={"내역": st.column_config.TextColumn(width="large"),
                                           "증빙 첨부": st.column_config.SelectboxColumn(options=["Y", "N"])})
        go_btn = st.form_submit_button("점검 시작", type="primary")
    if go_btn:
        try:
            claim = claim_from_editor(h, ed)
        except Exception as e:  # noqa: BLE001
            st.error(f"입력을 읽지 못했습니다: {e}")
            return
        with st.spinner("에이전트가 점검하고 있습니다: 접수 확인 → 계산 → 판정 → 검증 (10~20초)…"):
            try:
                rid = svc.start_claim(claim, report_total=report_total)
            except Exception as e:  # noqa: BLE001
                st.error(f"점검하지 못했습니다: {e}")
                return
        go("대기열", rid)


# ── 페이지: 계획서 접수 ───────────────────────────────────
def page_plan_intake() -> None:
    st.subheader("계획서 접수")
    st.caption("활동계획서가 들어온 상황입니다. 에이전트가 학회를 조회하고(목록에 없으면 웹 검색) 담당자용 요약을 만듭니다. 승인은 담당자가 합니다.")
    src = st.radio("가져오기", ["예시 계획서", "계획서 PDF·HWP 올리기", "YAML 올리기"], horizontal=True)
    if src == "예시 계획서":
        plans = load_plans()
        pid = st.selectbox("계획서", list(plans), format_func=lambda k: f"{k} · {plans[k].department} · {plans[k].conference_name}")
        d = plans[pid].model_dump()
    elif src == "계획서 PDF·HWP 올리기":
        from pathfinder.parsers.forms import parse_form, plan_dict
        up = st.file_uploader("활동계획서 (PDF 또는 HWP)", type=["pdf", "hwp"])
        st.caption("예시: data/samples/docs/활동계획서_PL-015.pdf 등")
        if up is None:
            return
        try:
            with st.spinner("계획서를 읽고 있습니다…"):
                doc = parse_form(up.name, up.getvalue(), "plan")
        except Exception as e:  # noqa: BLE001
            st.error(f"계획서를 읽지 못했습니다: {e}")
            return
        show_form_doc(doc)
        d = plan_dict(doc, Path(up.name).stem.split("_")[-1][:20])
        d["return_"] = d.pop("return")
        for k in ("event_start", "event_end", "depart", "return_"):
            d[k] = d[k] or date.today()
        st.caption("읽지 못한 칸은 아래에서 채워 주세요.")
    else:
        up = st.file_uploader("data/samples/plans.yaml 과 같은 형식", type=["yaml", "yml"])
        if up is None:
            return
        plans = plans_from_yaml_text(up.getvalue().decode("utf-8"))
        d = plans[st.selectbox("계획서", list(plans))].model_dump()
    with st.form("plan-form"):
        a, b, c3 = st.columns(3)
        d["plan_id"] = a.text_input("계획서ID", d["plan_id"])
        d["student_name"] = b.text_input("학생", d["student_name"])
        d["department"] = c3.text_input("학과", d["department"])
        a, b, c3 = st.columns([2, 1, 1])
        d["conference_name"] = a.text_input("학회명", d["conference_name"])
        d["country"] = b.text_input("국가", d["country"])
        d["city"] = c3.text_input("도시", d["city"])
        a, b, c3, e = st.columns(4)
        d["event_start"] = a.date_input("학회 시작일", d["event_start"])
        d["event_end"] = b.date_input("학회 종료일", d["event_end"])
        d["depart"] = c3.date_input("출국일", d["depart"])
        d["return_"] = e.date_input("귀국일", d["return_"])
        d["title"] = st.text_input("활동명", d["title"])
        d["purpose"] = st.text_area("목적", d["purpose"], height=80)
        st.markdown("**7. 소요예산**")
        bd = st.data_editor(pd.DataFrame([{k: r[k] for k in ("item", "detail", "amount_krw")} for r in d["budget"]],
                                         columns=["item", "detail", "amount_krw"])
                            .rename(columns={"item": "칸", "detail": "내역", "amount_krw": "금액(원)"}),
                            num_rows="dynamic", hide_index=True, width="stretch",
                            column_config={"칸": st.column_config.SelectboxColumn(
                                options=["항공료", "교통비(국내)", "숙박비", "여행자보험료", "참가등록비", "기타"])})
        go_btn = st.form_submit_button("요약 시작", type="primary")
    if go_btn:
        d["budget"] = [{"item": r["칸"], "detail": r["내역"] or "", "amount_krw": int(r["금액(원)"] or 0)}
                       for _, r in bd.iterrows() if clean(r["칸"])]
        try:
            new = plan_from_dict(d)
        except Exception as e:  # noqa: BLE001
            st.error(f"입력을 읽지 못했습니다: {e}")
            return
        with st.spinner("학회를 조회하고 요약하고 있습니다 (웹 검색이 있으면 20초 안팎)…"):
            rid = svc.start_plan(new)
        go("대기열", rid)


# ── 페이지: 발송함 ────────────────────────────────────────
def page_outbox() -> None:
    st.subheader("발송함")
    st.caption("담당자가 승인한 학생 메일입니다. 실제 발송은 하지 않습니다(POVIS·메일 연동은 범위 밖).")
    mails = svc.outbox()
    if not mails:
        st.info("아직 승인된 메일이 없습니다.")
    kinds = {"correction": "보완 요청", "completion": "정산 완료", "plan_correction": "계획서 정정"}
    for m in reversed(mails):
        with st.expander(f"{m['created_at']} · {m['ref_id']} · [{kinds.get(m['kind'], m['kind'])}] {m['subject']}"):
            st.caption(f"받는 사람 {m['to_name']}" + (f" · 담당자 메모: {m['approved_comment']}" if m["approved_comment"] else ""))
            st.code(m["body"], language=None)


# ── 페이지: 품질 지표 ─────────────────────────────────────
def page_metrics() -> None:
    st.subheader("품질 지표")
    st.caption("이 화면에서 처리한 건만 셉니다. 섀도 런에서는 같은 지표로 담당자-에이전트 일치도를 모읍니다.")
    m = svc.metrics()
    c = st.columns(5)
    c[0].metric("처리 완료", f"{m['n_done']} / {m['n_runs']}건")
    c[1].metric("1차 통과율", "-" if m["first_pass_rate"] is None else f"{m['first_pass_rate']:.0%}",
                help="재제출이 아닌 건 중 승인 비율 (신청 품질)")
    c[2].metric("담당자-에이전트 일치", "-" if m["agreement"] is None else f"{m['agreement']:.0%}",
                help=f"담당자가 초안을 그대로 확정한 비율 ({m['n_reviews']}건, 검토 품질)")
    c[3].metric("발송함", f"{m['outbox']}통")
    c[4].metric("LLM 비용 합계", f"${m['cost_usd']:.4f}")
    left, right = st.columns(2)
    with left:
        st.markdown("**결함 코드 파레토**")
        if m["defects"]:
            st.bar_chart(pd.DataFrame({"건수": m["defects"]}).rename(
                index=lambda k: f"{k} {DEFECT_NAMES.get(k, '')}"), horizontal=True)
        else:
            st.caption("아직 결함이 없습니다.")
    with right:
        st.markdown("**최종 판정**")
        st.bar_chart(pd.DataFrame({"건수": m["verdicts"]}), horizontal=True)
    rv = svc.store().staff_reviews()
    if rv:
        st.markdown("**담당자 결정 기록**")
        st.dataframe(pd.DataFrame(rv)[["reviewed_at", "claim_id", "action", "staff_verdict", "staff_agreed", "comment"]]
                     .rename(columns={"reviewed_at": "시각", "claim_id": "신청ID", "action": "결정",
                                      "staff_verdict": "담당자 판정", "staff_agreed": "초안과 일치", "comment": "메모"}),
                     hide_index=True, width="stretch")

    st.divider()
    quality_section()


def _pchart_view(pc) -> None:
    import altair as alt

    df = pd.DataFrame([{"주": p.label, "정정 발생률": round(p.p, 3), "UCL": round(p.ucl, 3), "LCL": round(p.lcl, 3),
                        "신청": p.n, "정정": p.defective, "구간": p.phase, "신호": p.signal or "없음"} for p in pc.points])
    x = alt.X("주:N", sort=None, axis=alt.Axis(labelAngle=-45, title=None))
    tip = ["주", "구간", "신청", "정정", alt.Tooltip("정정 발생률:Q", format=".0%"),
           alt.Tooltip("UCL:Q", format=".2f"), alt.Tooltip("LCL:Q", format=".2f"), "신호"]
    color = alt.Color("구간:N", scale=alt.Scale(domain=["기준", "이후"], range=["#666666", "#257de0"]),
                      legend=alt.Legend(orient="top", title=None))
    line = alt.Chart(df).mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=60)).encode(
        x=x, y=alt.Y("정정 발생률:Q", scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format="%", title="정정 발생률")), color=color, tooltip=tip)
    lim = [alt.Chart(df).mark_line(interpolate="step-after", strokeDash=[5, 4], strokeWidth=1, color="#f47230")
           .encode(x=x, y=alt.Y(f"{c}:Q", title=None)) for c in ("UCL", "LCL")]
    center = alt.Chart(pd.DataFrame({"y": [pc.pbar]})).mark_rule(color="#b8b8b8", strokeDash=[2, 3]).encode(y=alt.Y("y:Q", title=None))
    sig = alt.Chart(df[df["신호"] != "없음"]).mark_point(shape="diamond", size=170, filled=True, color="#ec4647",
                                                       stroke="white", strokeWidth=2).encode(x=x, y=alt.Y("정정 발생률:Q", title=None), tooltip=tip)
    st.altair_chart(alt.layer(center, *lim, line, sig).properties(height=300), width="stretch")
    st.caption(f"중심선 {pc.pbar:.0%} (기준 {pc.n_base}주 평균), 주황 점선은 3시그마 관리 한계(주별 건수에 따라 달라짐), "
               "빨간 마름모는 이상 신호입니다.")


def _pareto_view(rows: list[dict], title: str) -> None:
    import altair as alt

    st.markdown(f"**{title}**")
    if not rows:
        st.caption("아직 결함이 없습니다.")
        return
    df = pd.DataFrame([{"결함": r["name"], "건수": r["count"], "비율": r["share"], "누적": r["cum"],
                        "표시": f"{r['count']}건 · 누적 {r['cum']:.0%}"} for r in rows])
    base = alt.Chart(df).encode(y=alt.Y("결함:N", sort=None, title=None), x=alt.X("건수:Q", title=None, axis=None, scale=alt.Scale(domainMax=max(df["건수"]) * 1.35)))
    tip = ["결함", "건수", alt.Tooltip("비율:Q", format=".0%"), alt.Tooltip("누적:Q", format=".0%")]
    bars = base.mark_bar(color="#257de0", cornerRadiusEnd=4, size=18).encode(tooltip=tip)
    text = base.mark_text(align="left", dx=6, color="#191919").encode(text="표시:N")
    st.altair_chart((bars + text).properties(height=34 * len(df) + 30), width="stretch")


def quality_section() -> None:
    """품질 관리: 결함이 어디서 생기는지(파레토)와 정정 발생률이 관리 상태인지(p-chart)를 보고 개선 조치로 잇는다."""
    from pathfinder.ui import quality as q

    st.subheader("품질 관리")
    src = st.radio("자료", ["운영 시뮬레이션 (24주)", "이 화면에서 처리한 건"], horizontal=True, key="q-src",
                   help="시뮬레이션은 합성 테스트셋에서 주마다 신청을 뽑고, 13주차부터 학생 사전 점검을 도입했다고 가정합니다.")
    if src.startswith("운영"):
        c = st.columns(3)
        adoption = c[0].slider("사전 점검 사용률 (가정)", 0.0, 1.0, 0.6, 0.1)
        fix = c[1].slider("지적받은 결함을 고치는 비율 (가정)", 0.0, 1.0, 0.8, 0.1)
        n_week = c[2].slider("주당 신청 건수 (가정)", 10, 60, 20, 5)
        pts, before, after = q.simulate_operation(svc.sim_claims(), n_per_week=n_week, adoption=adoption, fix=fix)
        st.warning("시뮬레이션입니다. 결함 분포는 합성 테스트셋의 설계값이고 사용률과 수정률은 가정입니다. "
                   "실제 운영에서는 같은 화면이 처리 기록으로 그려집니다.", icon="⚠️")
    else:
        pts, before, after = q.weekly_points(svc.quality_records()), svc.metrics()["defects"], {}
    if not pts:
        st.caption("처리 완료된 신청이 아직 없습니다. '정산 접수'에서 신청을 넣고 담당자 확정까지 마치면 여기에 쌓입니다.")
        return
    pc = q.p_chart(pts)
    base_pts = [p for p in pc.points if p.phase == "기준"]
    post = [p for p in pc.points if p.phase == "이후"]
    m = st.columns(4)
    m[0].metric("정정 발생률 (기준 구간)", f"{pc.pbar:.0%}", help="정정이 발생한 신청 / 전체 신청. 1 − 1차 통과율")
    m[1].metric("1차 통과율 (기준 구간)", f"{1 - pc.pbar:.0%}")
    if post and sum(p.n for p in post):
        p_after = sum(p.defective for p in post) / sum(p.n for p in post)
        m[2].metric("정정 발생률 (도입 후)", f"{p_after:.0%}", delta=f"{(p_after - pc.pbar) * 100:+.0f}%p", delta_color="inverse")
    m[3].metric("이상 신호", f"{len(pc.signals)}주", help="한계 밖의 점, 또는 중심선 한쪽으로 8주 연속")
    st.markdown("**정정 발생률 p-chart (주별)**")
    if len(base_pts) < 8:
        st.caption(f"기준 구간이 {len(base_pts)}주뿐이라 관리 한계는 참고용입니다. 보통 20주 이상으로 한계를 정합니다.")
    _pchart_view(pc)
    if pc.signals:
        with st.expander(f"이상 신호 {len(pc.signals)}주 보기", expanded=False):
            st.dataframe(pd.DataFrame([{"주": p.label, "신청": p.n, "정정": p.defective, "발생률": f"{p.p:.0%}",
                                        "신호": p.signal} for p in pc.signals]), hide_index=True, width="stretch")
    rows = q.pareto(before)
    left, right = st.columns(2)
    with left:
        _pareto_view(rows, "결함 파레토" + (" (도입 전)" if after else ""))
    with right:
        if after:
            _pareto_view(q.pareto(after), "결함 파레토 (도입 후)")
    st.markdown("**중점 관리 결함과 예방 조치**")
    st.caption("누적 80%에 드는 결함입니다. 검사에서 걸러 내는 데 그치지 않고, 결함이 생기는 자리(양식, 안내, 입력 화면)를 고칩니다.")
    for r in q.vital_few(rows):
        cause, action = q.ACTIONS.get(r["code"], ("", ""))
        with st.container(border=True):
            st.markdown(f"**{r['name']}** · {r['count']}건 ({r['share']:.0%})")
            st.markdown(f"<span class='small'>원인</span> {cause}  \n<span class='small'>조치</span> {action}",
                        unsafe_allow_html=True)


{"대기열": page_queue, "정산 접수": page_claim_intake, "계획서 접수": page_plan_intake,
 "발송함": page_outbox, "품질 지표": page_metrics}[page]()
