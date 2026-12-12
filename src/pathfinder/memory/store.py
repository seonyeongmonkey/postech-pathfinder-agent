"""P4 Ch02 패턴(sqlite3 + SQL 조회 도구): 판정·담당자 결정·실행 상태 저장소.

강의의 InMemorySaver(체크포인트)는 runs.state_json 으로, InMemoryStore(장기 기억)는 case_memory 테이블로 바꿨다.
영속성이 있어 HITL 로 멈춘 실행을 다른 프로세스(API, 화면)에서 이어 갈 수 있다.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from pathfinder.settings import ROOT

DEFAULT_DB = ROOT / "workspace" / "pathfinder.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS claims(
    claim_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL, source TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS decisions(
    id INTEGER PRIMARY KEY AUTOINCREMENT, claim_id TEXT, run_id TEXT, attempt INTEGER,
    decision_json TEXT, verifier_json TEXT, verdict TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS staff_reviews(
    id INTEGER PRIMARY KEY AUTOINCREMENT, claim_id TEXT, decision_id INTEGER, action TEXT,
    staff_verdict TEXT, staff_agreed INTEGER, comment TEXT, line_overrides_json TEXT, reviewed_at TEXT);
CREATE TABLE IF NOT EXISTS receipts_index(
    receipt_no TEXT, claim_id TEXT, student_key TEXT, line_no INTEGER,
    PRIMARY KEY(receipt_no, claim_id, line_no));
CREATE TABLE IF NOT EXISTS case_memory(
    id INTEGER PRIMARY KEY AUTOINCREMENT, namespace TEXT, item TEXT, defect_code TEXT,
    summary TEXT, decision TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS runs(
    run_id TEXT PRIMARY KEY, mode TEXT, model_judge TEXT, model_verifier TEXT, threshold REAL,
    started_at TEXT, metrics_json TEXT, state_json TEXT);
CREATE TABLE IF NOT EXISTS plan_reviews(
    id INTEGER PRIMARY KEY AUTOINCREMENT, plan_id TEXT, run_id TEXT, action TEXT, comment TEXT,
    review_json TEXT, reviewed_at TEXT);
CREATE TABLE IF NOT EXISTS outbox(
    id INTEGER PRIMARY KEY AUTOINCREMENT, ref_id TEXT, run_id TEXT, kind TEXT, to_name TEXT,
    subject TEXT, body TEXT, approved_comment TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS student_answers(
    id INTEGER PRIMARY KEY AUTOINCREMENT, claim_id TEXT, run_id TEXT, question TEXT, answer TEXT,
    created_at TEXT);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path = DEFAULT_DB) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ── claims ───────────────────────────────────────────────
    def save_claim(self, claim_id: str, payload: dict[str, Any], source: str = "testset") -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO claims VALUES (?,?,?,?)",
            (claim_id, json.dumps(payload, ensure_ascii=False, default=str), source, _now()),
        )
        self.conn.commit()

    # ── decisions ────────────────────────────────────────────
    def save_decision(self, claim_id: str, run_id: str, attempt: int, decision: dict, verifier: dict | None,
                      verdict: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO decisions(claim_id, run_id, attempt, decision_json, verifier_json, verdict, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (claim_id, run_id, attempt, json.dumps(decision, ensure_ascii=False, default=str),
             json.dumps(verifier, ensure_ascii=False, default=str) if verifier else None, verdict, _now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    # ── staff reviews ────────────────────────────────────────
    def save_staff_review(self, claim_id: str, decision_id: int | None, action: str, staff_verdict: str,
                          staff_agreed: bool, comment: str, line_overrides: list[dict]) -> int:
        cur = self.conn.execute(
            "INSERT INTO staff_reviews(claim_id, decision_id, action, staff_verdict, staff_agreed, comment,"
            " line_overrides_json, reviewed_at) VALUES (?,?,?,?,?,?,?,?)",
            (claim_id, decision_id, action, staff_verdict, int(staff_agreed), comment,
             json.dumps(line_overrides, ensure_ascii=False), _now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def staff_reviews(self, claim_id: str | None = None) -> list[dict]:
        q, args = "SELECT * FROM staff_reviews", ()
        if claim_id:
            q, args = q + " WHERE claim_id=?", (claim_id,)
        return [dict(r) for r in self.conn.execute(q + " ORDER BY id", args)]

    # ── receipts (신청 간 중복 조회, dup_sql) ─────────────────
    def index_receipts(self, claim_id: str, student_key: str | None, lines: list[tuple[str, int]]) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO receipts_index VALUES (?,?,?,?)",
            [(receipt, claim_id, student_key, line_no) for receipt, line_no in lines],
        )
        self.conn.commit()

    def query(self, sql: str, args: tuple = ()) -> list[dict]:
        """읽기 전용 SQL 조회 (P4 Ch02 SQL 도구 패턴)."""
        if not sql.lstrip().upper().startswith("SELECT"):
            raise ValueError("SELECT 문만 허용합니다.")
        return [dict(r) for r in self.conn.execute(sql, args)]

    # ── case memory ──────────────────────────────────────────
    def put_case(self, namespace: str, item: str, defect_code: str, summary: str, decision: str) -> None:
        self.conn.execute(
            "INSERT INTO case_memory(namespace, item, defect_code, summary, decision, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (namespace, item, defect_code, summary, decision, _now()),
        )
        self.conn.commit()

    def cases(self, namespace: str | None = None) -> list[dict]:
        q, args = "SELECT * FROM case_memory", ()
        if namespace:
            q, args = q + " WHERE namespace=?", (namespace,)
        return [dict(r) for r in self.conn.execute(q + " ORDER BY id DESC", args)]

    # ── runs (체크포인트) ─────────────────────────────────────
    def save_run(self, run_id: str, state: dict, mode: str = "orchestrator", model_judge: str = "",
                 model_verifier: str = "", threshold: float = 0.7, metrics: dict | None = None) -> None:
        row = self.conn.execute("SELECT started_at FROM runs WHERE run_id=?", (run_id,)).fetchone()
        started = row["started_at"] if row else _now()
        self.conn.execute(
            "INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?,?,?,?)",
            (run_id, mode, model_judge, model_verifier, threshold, started,
             json.dumps(metrics or {}, ensure_ascii=False, default=str),
             json.dumps(state, ensure_ascii=False, default=str)),
        )
        self.conn.commit()

    def load_run(self, run_id: str) -> dict:
        row = self.conn.execute("SELECT state_json FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if not row:
            raise KeyError(f"run {run_id} 없음")
        return json.loads(row["state_json"])

    # ── student answers ──────────────────────────────────────
    def save_student_answer(self, claim_id: str, run_id: str, question: str, answer: str) -> None:
        self.conn.execute(
            "INSERT INTO student_answers(claim_id, run_id, question, answer, created_at) VALUES (?,?,?,?,?)",
            (claim_id, run_id, question, answer, _now()),
        )
        self.conn.commit()

    # ── plan reviews (계획서 심사 담당자 결정) ─────────────────
    def save_plan_review(self, plan_id: str, run_id: str, action: str, comment: str, review: dict | None) -> int:
        cur = self.conn.execute(
            "INSERT INTO plan_reviews(plan_id, run_id, action, comment, review_json, reviewed_at) VALUES (?,?,?,?,?,?)",
            (plan_id, run_id, action, comment, json.dumps(review, ensure_ascii=False, default=str), _now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def plan_reviews(self, plan_id: str | None = None) -> list[dict]:
        q, args = "SELECT * FROM plan_reviews", ()
        if plan_id:
            q, args = q + " WHERE plan_id=?", (plan_id,)
        return [dict(r) for r in self.conn.execute(q + " ORDER BY id", args)]

    # ── outbox (담당자가 승인한 학생 메일. 실제 발송은 POVIS·메일 연동 몫) ──
    def save_mail(self, ref_id: str, run_id: str, kind: str, to_name: str, subject: str, body: str,
                  approved_comment: str = "") -> int:
        cur = self.conn.execute(
            "INSERT INTO outbox(ref_id, run_id, kind, to_name, subject, body, approved_comment, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (ref_id, run_id, kind, to_name, subject, body, approved_comment, _now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def outbox(self, ref_id: str | None = None) -> list[dict]:
        q, args = "SELECT * FROM outbox", ()
        if ref_id:
            q, args = q + " WHERE ref_id=?", (ref_id,)
        return [dict(r) for r in self.conn.execute(q + " ORDER BY id", args)]
