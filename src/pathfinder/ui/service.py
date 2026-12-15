"""담당자 화면과 오케스트레이터 사이의 얇은 층 (화면 코드는 여기만 부른다).

화면은 버튼을 누를 때마다 스크립트를 처음부터 다시 실행하므로(Streamlit), 실행 상태는 메모리에 두지 않고
SQLite runs.state_json 에서 불러와 이어 간다. 오케스트레이터의 load(run_id) → resume(응답) 그대로다.
같은 함수를 FastAPI(M7)도 쓸 수 있다.
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from pathfinder.domain.models import Claim, Plan
from pathfinder.memory.store import Store
from pathfinder.orchestrator.agent import MAIL_APPROVAL, STAFF_REVIEW, SettlementOrchestrator
from pathfinder.orchestrator.plan_flow import PlanOrchestrator
from pathfinder.parsers.testset import TestSet, load_testset
from pathfinder.settings import ROOT

UI_DB = Path(os.environ.get("PF_UI_DB") or ROOT / "workspace" / "staff_ui.db")
STUDENT_KEY = "demo-student"


@lru_cache(maxsize=1)
def testset() -> TestSet:
    """환율표(가상)와 예시 신청건. 업로드한 신청건도 이 환율표로 환산한다."""
    return load_testset()


def store(db: str | Path | None = None) -> Store:
    db = db or UI_DB
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    return Store(db)


def _run(coro):
    return asyncio.run(coro)


# ── 시작 ─────────────────────────────────────────────────
def start_claim(claim: Claim, db: str | Path | None = None, previous_run_id: str | None = None,
                report_total: int | None = None) -> str:
    """report_total: 활동보고서(PDF/HWP) 소요비용 표 합계. 영수증 합계와 다르면 접수 단계에서 학생에게 묻는다."""
    async def go():
        o = await SettlementOrchestrator.setup(claim=claim, fx=testset().fx, store=store(db),
                                               student_key=STUDENT_KEY, previous_run_id=previous_run_id,
                                               report_total=report_total)
        await o.run()
        return o.state.run_id
    return _run(go())


def read_receipt_images(files: list[tuple[str, bytes]], claim_id: str) -> tuple[list[dict], list[str]]:
    """영수증 사진 → 신청항목 행. LLM 이 글자를 옮겨 적고, 원화 환산은 코드(결제일 환율)가 한다."""
    from pathfinder.parsers.receipt_images import read_receipts, to_line_row

    got = _run(read_receipts(files))
    rows, warns = [], []
    for i, ((name, _), g) in enumerate(zip(files, got), 1):
        if isinstance(g, Exception):
            warns.append(f"{name}: 읽지 못했습니다 ({type(g).__name__}).")
            continue
        row, w = to_line_row(g, claim_id, i, testset().fx, name)
        rows.append(row)
        warns += w
    return rows, warns


def start_plan(plan: Plan, db: str | Path | None = None) -> str:
    async def go():
        o = await PlanOrchestrator.setup(plan=plan, store=store(db))
        await o.run()
        return o.state.run_id
    return _run(go())


# ── 재개 ─────────────────────────────────────────────────
def resume(run_id: str, response: dict[str, Any], db: str | Path | None = None) -> None:
    async def go():
        st = store(db)
        mode = st.query("SELECT mode FROM runs WHERE run_id=?", (run_id,))[0]["mode"]
        cls = PlanOrchestrator if mode == "plan" else SettlementOrchestrator
        o = await cls.load(run_id, store=st)
        await o.resume(response)
    _run(go())


# ── 조회 ─────────────────────────────────────────────────
@dataclass
class RunView:
    run_id: str
    kind: str              # 정산 / 계획서
    ref_id: str            # 신청ID / 계획서ID
    started_at: str
    waiting: str           # 담당자 검토 / 메일 승인 / 학생 답변 / 계획서 심사 / 완료
    summary: str
    state: dict

    @property
    def payload(self) -> dict:
        h = self.state.get("hitl_interrupts") or []
        return h[0]["payload"] if h else {}


def _waiting(state: dict, mode: str) -> str:
    h = state.get("hitl_interrupts") or []
    if not h:
        return "완료"
    name = h[0].get("tool_name")
    if mode == "plan":
        return "계획서 심사"
    return {STAFF_REVIEW: "담당자 검토", MAIL_APPROVAL: "메일 승인"}.get(name, "학생 답변")


def _summary(state: dict, mode: str, waiting: str) -> str:
    if mode == "plan":
        p = state["plan"]
        tail = f"심사 결과 {state.get('decision')}" if waiting == "완료" else f"확인 사항 {len(state.get('flags') or [])}건"
        return f"{p['department']} · {p['conference_name']} · {tail}"
    c = state["claim"]
    d = state.get("final") or state.get("draft")
    total = sum(l["claimed_krw"] for l in c["lines"])
    if d:
        head = f"{d['verdict']} 초안" if waiting == "담당자 검토" else d["verdict"]
        s = f"{head} · 신청 {total:,}원 → 인정 {d['total']:,}원"
    else:
        s = f"신청 {total:,}원 · 접수 중"
    if state.get("previous_run_id"):
        s += " · 재제출"
    if state.get("status"):
        s += f" · {state['status']}"
    return s


def list_runs(db: str | Path | None = None) -> list[RunView]:
    out = []
    for r in store(db).query("SELECT run_id, mode, started_at, state_json FROM runs ORDER BY started_at DESC, run_id"):
        state = json.loads(r["state_json"])
        mode = r["mode"]
        waiting = _waiting(state, mode)
        ref = state["plan"]["plan_id"] if mode == "plan" else state["claim"]["claim_id"]
        out.append(RunView(r["run_id"], "계획서" if mode == "plan" else "정산", ref, r["started_at"], waiting,
                           _summary(state, mode, waiting), state))
    return out


def get_run(run_id: str, db: str | Path | None = None) -> RunView:
    return next(r for r in list_runs(db) if r.run_id == run_id)


def superseded(db: str | Path | None = None) -> set[str]:
    """재제출로 대체된 지난 실행 (대기열에서 '재제출 받기'를 다시 보이지 않게)."""
    return {r.state.get("previous_run_id") for r in list_runs(db) if r.state.get("previous_run_id")}


def outbox(db: str | Path | None = None) -> list[dict]:
    return store(db).outbox()


def metrics(db: str | Path | None = None) -> dict:
    """품질 지표: 담당자-에이전트 일치율, 판정 분포, 결함 코드 파레토, 비용."""
    st = store(db)
    reviews = st.staff_reviews()
    runs = [r for r in list_runs(db) if r.kind == "정산"]
    done = [r for r in runs if r.waiting == "완료" and r.state.get("final")]
    defects: dict[str, int] = {}
    for r in done:
        for j in r.state["final"]["lines"]:
            if j["defect_code"]:
                defects[j["defect_code"]] = defects.get(j["defect_code"], 0) + 1
        for d in r.state["final"].get("claim_level_defects") or []:
            defects[d] = defects.get(d, 0) + 1
    first_pass = [r for r in done if not r.state.get("previous_run_id")]
    cost = sum((r.state.get("usage") or {}).get("cost_usd", 0.0) for r in list_runs(db))
    return {
        "n_runs": len(runs), "n_done": len(done),
        "agreement": (sum(1 for x in reviews if x["staff_agreed"]) / len(reviews)) if reviews else None,
        "n_reviews": len(reviews),
        "verdicts": {v: sum(1 for r in done if r.state["final"]["verdict"] == v) for v in ("승인", "정정요청")},
        "first_pass_rate": (sum(1 for r in first_pass if r.state["final"]["verdict"] == "승인") / len(first_pass))
        if first_pass else None,
        "defects": dict(sorted(defects.items(), key=lambda x: -x[1])),
        "cost_usd": cost,
        "outbox": len(st.outbox()),
    }


def quality_records(db: str | Path | None = None) -> list[tuple[str, bool]]:
    """품질 관리 화면: 처리 완료된 첫 제출 건의 (접수 시각, 정정 발생 여부)."""
    out = []
    for r in list_runs(db):
        if r.kind == "정산" and r.waiting == "완료" and r.state.get("final") and not r.state.get("previous_run_id"):
            out.append((r.started_at, r.state["final"]["verdict"] != "승인"))
    return out


def sim_claims() -> list[tuple[str, list[str]]]:
    """운영 시뮬레이션의 모집단: 합성 테스트셋 100건의 (정답 판정, 결함 코드)."""
    ts = testset()
    return [(g.verdict, sorted(g.defect_set | ({"D6"} if g.d6 else set()))) for g in ts.gold_claims.values()]


def reset(db: str | Path | None = None) -> None:
    """화면 데모 기록을 비운다(파일은 열린 연결이 있을 수 있어 지우지 않고 행만 지운다)."""
    st = store(db)
    for t in ("claims", "decisions", "staff_reviews", "receipts_index", "case_memory", "runs", "plan_reviews",
              "outbox", "student_answers"):
        st.conn.execute(f"DELETE FROM {t}")
    st.conn.commit()
