"""M4 데모: 접수 → 판정 → 검증 → 담당자 HITL(중단·재개) → 리포트, SQLite 기록.

    python scripts/run_demo.py                 # 정해 둔 학생·담당자 응답으로 자동 진행
    python scripts/run_demo.py --interactive   # 학생·담당자 응답을 직접 입력
    python scripts/run_demo.py --claims PF-016 PF-085

데모 신청건 (테스트셋 합성 데이터)
- PF-015 정상 → 자동 승인 (HITL 없음)
- PF-016 개인 일정 숙박(D2) → 정정요청 메일 발송 전 담당자 승인
- PF-025 식비(D1) → 담당자가 안내 문구를 고쳐서(edit) 승인
- PF-001 숙박 영수증 누락 → 접수 단계에서 학생에게 질문(AskUserQuestion) → 판정 → 담당자 승인
- PF-085 2인 1실(D6) → 담당자확인, 담당자 결정이 사례 메모리에 저장됨
- PF-086 2인 1실(D6) → 앞 건의 담당자 결정을 사례로 찾아 참고
중단된 실행은 프로세스를 새로 띄운 것처럼 SettlementOrchestrator.load(run_id) 로 이어 간다.
"""

from __future__ import annotations

import argparse
import asyncio
import json

from pathfinder.llm.observability import flush, setup_langfuse
from pathfinder.memory.store import Store
from pathfinder.orchestrator.agent import STAFF_REVIEW, SettlementOrchestrator
from pathfinder.parsers.testset import load_testset
from pathfinder.settings import ROOT

DEMO_CLAIMS = ["PF-015", "PF-016", "PF-025", "PF-001", "PF-085", "PF-086"]

# 정해 둔 담당자 응답
STAFF = {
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


async def demo(claim_ids: list[str], interactive: bool, db: str) -> None:
    setup_langfuse()
    ts = load_testset()
    claims = {c.claim_id: c for c in ts.claims}
    store = Store(db)
    for cid in claim_ids:
        hr(f"{cid}  (정답: {ts.gold_claims[cid].verdict} {ts.gold_claims[cid].defect_types or ''})")
        orch = await SettlementOrchestrator.setup(claim=claims[cid], fx=ts.fx, store=store, student_key="demo-student")
        await orch.run()
        while orch.state.hitl_interrupts:
            h = orch.state.hitl_interrupts[0]
            run_id = orch.state.run_id
            if h.tool_name == STAFF_REVIEW:
                p = h.payload
                print(f"[중단: 담당자 검토] {p['reason']}")
                print(p["staff_summary"])
                print("--- 학생 안내 초안 ---\n" + p["student_notice_draft"])
                resp = staff_response(cid, p, interactive)
                print(f"[담당자 응답] {json.dumps(resp, ensure_ascii=False)}")
            else:
                print(f"[중단: 학생 질문] 단계 {orch.state.phase.value}")
                resp = {"answers": student_answers(h.payload["questions"], interactive)}
            # 다른 프로세스(API·화면)에서 이어 가는 상황: 저장된 상태로 새로 불러와 재개
            orch = await SettlementOrchestrator.load(run_id, store=store)
            await orch.resume(resp)
        s = orch.state
        print(f"[완료] 단계 기록: {' → '.join(s.phase_log)}")
        print(f"판정 에이전트 도구 호출: {' → '.join(s.judge_tool_trace)} (제공한 과거 사례 {s.cases_offered}건)")
        print(f"최종 판정: {s.final.verdict}, 인정 총액 {s.final.total:,}원 | LLM {s.usage['llm_calls']}회, ${s.usage['cost_usd']:.5f}")
        if s.intake_notes:
            print(f"접수 메모: {s.intake_notes}")
        print("--- 최종 학생 안내 ---\n" + s.report["student_notice"])
    flush()

    hr("SQLite 기록")
    for r in store.staff_reviews():
        print(f"staff_reviews: {r['claim_id']} {r['action']} → {r['staff_verdict']} (에이전트와 일치 {bool(r['staff_agreed'])}) {r['comment']}")
    for c in store.cases():
        print(f"case_memory: [{c['item']}/{c['defect_code'] or '-'}] {c['summary']} → {c['decision']}")
    for r in store.query("SELECT claim_id, question, answer FROM student_answers"):
        print(f"student_answers: {r['claim_id']} {r['question']} → {r['answer']}")
    n = store.query("SELECT COUNT(*) AS n FROM decisions")[0]["n"]
    print(f"decisions: {n}행, DB: {db}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--claims", nargs="*", default=DEMO_CLAIMS)
    ap.add_argument("--interactive", action="store_true")
    ap.add_argument("--db", default=str(ROOT / "workspace" / "demo.db"))
    ap.add_argument("--keep-db", action="store_true", help="기존 DB를 지우지 않는다(사례 메모리 누적)")
    args = ap.parse_args()
    from pathlib import Path

    if not args.keep_db and Path(args.db).exists():
        Path(args.db).unlink()
    asyncio.run(demo(args.claims, args.interactive, args.db))


if __name__ == "__main__":
    main()
