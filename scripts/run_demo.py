"""M5 데모: 계획서 심사 보조 → 정산 점검 → 담당자 HITL → 메일 발송 승인 → 재제출 → 최종 환급 보고 → 완료 메일.

    python scripts/run_demo.py                 # 정해 둔 학생·담당자 응답으로 자동 진행
    python scripts/run_demo.py --interactive   # 학생·담당자 응답을 직접 입력
    python scripts/run_demo.py --claims PF-016 PF-085 --plans PL-025

계획서 (합성 계획서 data/samples/plans.yaml, 가상 학회 목록 data/samples/conferences.yaml)
- PL-015 정상 → 담당자 승인, 정정 메일 없음
- PL-025 식비·현지교통비 예산 → 담당자 승인 + 정정 메일 발송함
- PL-099 학회 앞뒤 3일씩 일정 → 참고 사항 표시, 승인
- PL-201 생명과학과 학생 + 학회 날짜 불일치 + ESTA → 담당자 보류
- PL-202 학회 조회 안 됨 + 예산 한도 초과 → 담당자 반려

정산 (테스트셋 합성 데이터). 모든 건이 담당자를 거치고, 학생 메일은 담당자 승인 후에만 발송함에 들어간다.
- PF-015 정상 → 최종 환급 보고 → 담당자 확정 → 완료 메일(입금 예정 금액)
- PF-016 개인 일정 숙박(D2) → 정정 메일 승인
- PF-025 식비(D1) → 담당자가 안내 문구 수정(edit) → 새 메일 승인 → 재제출(식비 삭제) → 지난번 지적 해결 표시 → 완료 메일
- PF-001 숙박 영수증 누락 → 접수 단계에서 학생에게 질문 → 정정 메일 승인
- PF-085 2인 1실(D6) → 담당자 결정(정정요청) → 새 메일 승인, 결정은 사례 메모리에 저장
- PF-086 2인 1실(D6) → 앞 건의 담당자 결정을 사례로 찾아 참고 → 담당자 결정(승인) → 완료 메일
중단된 실행은 프로세스를 새로 띄운 것처럼 load(run_id) 로 이어 간다.
"""

from __future__ import annotations

import argparse
import asyncio
import json

from pathfinder.llm.observability import flush, setup_langfuse
from pathfinder.memory.store import Store
from pathfinder.orchestrator.agent import MAIL_APPROVAL, STAFF_REVIEW, SettlementOrchestrator
from pathfinder.orchestrator.plan_flow import PlanOrchestrator
from pathfinder.parsers.plans import load_plans
from pathfinder.parsers.testset import load_testset
from pathfinder.settings import ROOT

DEMO_PLANS = ["PL-015", "PL-025", "PL-099", "PL-201", "PL-202"]
PLAN_STAFF = {
    "PL-201": {"action": "hold", "comment": "학회 날짜가 조회 결과와 달라 학생에게 확인 요청"},
    "PL-202": {"action": "reject", "comment": "학회 개최 확인 불가, 예산 한도 초과"},
}
RESUBMIT = {"PF-025": lambda c: c.model_copy(update={"lines": [l for l in c.lines if l.item != "식비"]})}
DEMO_CLAIMS = ["PF-015", "PF-016", "PF-025", "PF-001", "PF-085", "PF-086"]

# 정해 둔 담당자 응답
STAFF = {
    "PF-015": {"action": "approve", "comment": "증빙·환율 확인, 환급액 확정"},
    "PF-025-re": {"action": "approve", "comment": "식비 삭제 확인, 환급액 확정"},
    "PF-016": {"action": "approve", "comment": "숙박 기간 확인, 안내대로 발송"},
    "PF-025": {"action": "edit", "comment": "식비 안내 문구 보강",
               "line_overrides": "__D1_MESSAGE__"},
    "PF-001": {"action": "approve", "comment": "영수증 첨부 후 재제출 안내"},
    "PF-085": {"action": "approve", "verdict": "정정요청",
               "comment": "2인 1실은 본인 부담분(절반)만 인정. 절반 금액으로 다시 신청하도록 안내"},
    "PF-086": {"action": "approve", "verdict": "승인",
               "comment": "2인 1실 본인 부담분(절반)만 신청해 인정"},
}


def hr(title: str) -> None:
    print("\n" + "=" * 70 + f"\n{title}\n" + "=" * 70)


def staff_response(claim_id: str, payload: dict, interactive: bool) -> dict:
    if interactive:
        print("담당자 응답을 JSON으로 입력하세요. 예: {\"action\": \"approve\"}")
        return json.loads(input("> "))
    resp = dict(STAFF.get(claim_id, {"action": "approve", "comment": "초안대로"}))
    if resp.get("line_overrides") == "__D1_MESSAGE__":
        d1 = [l for l in payload["lines"] if l["defect_code"] == "D1"]
        resp["line_overrides"] = [
            {"line_no": l["line_no"],
             "message": "식비는 Pathfinder 바우처 지원 항목이 아니어서 제외했습니다. 나머지 항목은 그대로 정산됩니다."}
            for l in d1
        ]
    if payload["draft_verdict"] == "담당자확인" and "verdict" not in resp:
        resp["verdict"] = "정정요청"
    return resp


def mail_response(payload: dict, interactive: bool) -> dict:
    print("--- 다시 쓴 학생 메일 ---\n" + payload["mail_draft"]["body"])
    if interactive:
        print("메일 발송 승인을 JSON으로 입력하세요. 예: {\"action\": \"send\"}")
        return json.loads(input("> "))
    return {"action": "send"}


def student_answers(questions: list[dict], interactive: bool) -> list[str]:
    answers = []
    for q in questions:
        opts = [o["label"] for o in q["options"]]
        print(f"[학생 질문] {q['question']}  선택지: {opts} (+ 기타 직접 입력)")
        if interactive:
            a = input("> ").strip() or opts[0]
        else:
            a = opts[0]
            print(f"  → 학생 답(자동): {a}")
        answers.append(a)
    return answers


async def run_plan(plan, store: Store, interactive: bool) -> None:
    hr(f"[계획서] {plan.plan_id}  {plan.department} · {plan.conference_name}")
    orch = await PlanOrchestrator.setup(plan=plan, store=store)
    await orch.run()
    p = orch.state.hitl_interrupts[0].payload
    print(f"[중단: 담당자 계획서 심사] {p['reason']}\n{p['brief']}")
    if p["mail_draft_if_approved"]:
        print("--- 승인 시 발송될 정정 메일 초안 ---\n" + p["mail_draft_if_approved"]["body"])
    if interactive:
        print("담당자 결정을 JSON으로 입력하세요. 예: {\"action\": \"approve\"}")
        resp = json.loads(input("> "))
    else:
        resp = PLAN_STAFF.get(plan.plan_id, {"action": "approve", "comment": "계획서 확인"})
    print(f"[담당자 결정] {json.dumps(resp, ensure_ascii=False)}")
    orch = await PlanOrchestrator.load(orch.state.run_id, store=store)
    await orch.resume(resp)
    s = orch.state
    print(f"[완료] 계획서 {s.decision} | 도구 호출 {' → '.join(s.tool_trace)} | LLM ${s.usage['cost_usd']:.5f}"
          f" | 발송함 {'정정 메일 1건' if s.outbox_id else '없음'}")


async def run_claim(claim, label: str, store: Store, ts, interactive: bool, previous_run_id: str | None = None):
    hr(label)
    orch = await SettlementOrchestrator.setup(claim=claim, fx=ts.fx, store=store, student_key="demo-student",
                                              previous_run_id=previous_run_id)
    await orch.run()
    cid = claim.claim_id
    while orch.state.hitl_interrupts:
        h = orch.state.hitl_interrupts[0]
        run_id = orch.state.run_id
        if h.tool_name == STAFF_REVIEW:
            p = h.payload
            print(f"[중단: 담당자 검토] {p['reason']}")
            for r in p["resubmission"]:
                print(f"  재제출 확인: {r['item']} ({r['before']}) → {r['status']}")
            print(p["staff_report"])
            if p["mail_draft"]:
                print("--- 승인 시 발송될 학생 메일 초안 ---\n" + p["mail_draft"]["body"])
            resp = staff_response(cid if not previous_run_id else cid + "-re", p, interactive)
            print(f"[담당자 응답] {json.dumps(resp, ensure_ascii=False)}")
        elif h.tool_name == MAIL_APPROVAL:
            print(f"[중단: 메일 발송 승인] {h.payload['reason']}")
            resp = mail_response(h.payload, interactive)
            print(f"[담당자 응답] {json.dumps(resp, ensure_ascii=False)}")
        else:
            print(f"[중단: 학생 질문] 단계 {orch.state.phase.value}")
            resp = {"answers": student_answers(h.payload["questions"], interactive)}
        # 다른 프로세스(API·화면)에서 이어 가는 상황: 저장된 상태로 새로 불러와 재개
        orch = await SettlementOrchestrator.load(run_id, store=store)
        await orch.resume(resp)
    s = orch.state
    print(f"[완료] {s.status} | 단계 기록: {' → '.join(s.phase_log)}")
    print(f"판정 에이전트 도구 호출: {' → '.join(s.judge_tool_trace)} (제공한 과거 사례 {s.cases_offered}건)")
    print(f"최종 판정: {s.final.verdict}, 인정 총액 {s.final.total:,}원 | LLM {s.usage['llm_calls']}회, ${s.usage['cost_usd']:.5f}")
    if s.intake_notes:
        print(f"접수 메모: {s.intake_notes}")
    if "student_mail" in s.report:
        print("--- 발송함에 들어간 학생 메일 ---\n" + s.report["student_mail"])
    return orch


async def demo(plan_ids: list[str], claim_ids: list[str], interactive: bool, db: str) -> None:
    setup_langfuse()
    store = Store(db)
    plans = load_plans()
    for pid in plan_ids:
        await run_plan(plans[pid], store, interactive)

    ts = load_testset()
    claims = {c.claim_id: c for c in ts.claims}
    for cid in claim_ids:
        g = ts.gold_claims[cid]
        orch = await run_claim(claims[cid], f"[정산] {cid}  (정답: {g.verdict} {g.defect_types or ''})", store, ts, interactive)
        if cid in RESUBMIT and orch.state.status == "보완 대기":
            await run_claim(RESUBMIT[cid](claims[cid]), f"[정산 재제출] {cid}", store, ts, interactive,
                            previous_run_id=orch.state.run_id)
    flush()

    hr("SQLite 기록")
    for r in store.plan_reviews():
        print(f"plan_reviews: {r['plan_id']} {r['action']} {r['comment']}")
    for r in store.staff_reviews():
        print(f"staff_reviews: {r['claim_id']} {r['action']} → {r['staff_verdict']} (에이전트와 일치 {bool(r['staff_agreed'])}) {r['comment']}")
    for m in store.outbox():
        print(f"outbox: {m['ref_id']} [{m['kind']}] {m['subject']}")
    for c in store.cases():
        print(f"case_memory: [{c['item']}/{c['defect_code'] or '-'}] {c['summary']} → {c['decision']}")
    for r in store.query("SELECT claim_id, question, answer FROM student_answers"):
        print(f"student_answers: {r['claim_id']} {r['question']} → {r['answer']}")
    n = store.query("SELECT COUNT(*) AS n FROM decisions")[0]["n"]
    print(f"decisions: {n}행, DB: {db}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plans", nargs="*", default=DEMO_PLANS)
    ap.add_argument("--claims", nargs="*", default=DEMO_CLAIMS)
    ap.add_argument("--interactive", action="store_true")
    ap.add_argument("--db", default=str(ROOT / "workspace" / "demo.db"))
    ap.add_argument("--keep-db", action="store_true", help="기존 DB를 지우지 않는다(사례 메모리 누적)")
    args = ap.parse_args()
    from pathlib import Path

    if not args.keep_db and Path(args.db).exists():
        Path(args.db).unlink()
    asyncio.run(demo(args.plans, args.claims, args.interactive, args.db))


if __name__ == "__main__":
    main()
