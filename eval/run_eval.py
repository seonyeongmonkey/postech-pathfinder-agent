"""평가 실행: 테스트셋 100건을 조건별로 판정하고 정답과 비교한다 (CLAUDE.md 12장).

    python -m eval.run_eval --mode rules [--set all|basic|hard] [--strict]
    python -m eval.run_eval --mode agent [--set all|basic|hard] [--model gpt-4o-mini] [--concurrency 8] [--limit N]

--mode rules   결정적 코드만 (LLM 없음). 기준선은 내역 키워드 포함(기본값)
--mode agent   B 조건: 판정 에이전트(도구 사용), 검증자 없음
--mode agent+verifier   C 조건: + 검증자(임계값 --threshold, 재판정 최대 2회) [--prd-rule 비교용]
--mode llm     A 조건, M6 에서 구현
--strict       rules.yaml 의 내역 키워드 분류(detail_keywords)를 끄고 PRD 국내 교통 키워드만 쓴다

채점에서 정답의 '기타(비자)' 는 '비자수수료' 와 같은 분류로 본다(parsers/testset.GOLD_CATEGORY_ALIASES).
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import statistics
import time
from datetime import datetime
from typing import Any

from eval.metrics import CODES, ClaimRow, compute_metrics
from pathfinder.domain.decision import escalation_decision, rules_decide
from pathfinder.domain.models import Claim, Decision
from pathfinder.domain.rules import load_rules
from pathfinder.parsers.testset import TestSet, load_testset
from pathfinder.settings import REPORTS_DIR
from pathfinder.tools.inspect_lines import compute_line_calcs


def _row(ts: TestSet, claim: Claim, d: Decision) -> ClaimRow:
    gold_lines = [ts.gold_lines[(claim.claim_id, l.line_no)] for l in claim.lines]
    return ClaimRow(claim.claim_id, claim.set_name or "", d, ts.gold_claims[claim.claim_id], gold_lines)


def line_mismatches(ts: TestSet, claims: list[Claim], rows: list[ClaimRow]) -> list[dict]:
    out = []
    by_id = {c.claim_id: c for c in claims}
    for r in rows:
        claim = by_id[r.claim_id]
        judg = {j.line_no: j for j in r.decision.lines}
        for line, g in zip(claim.lines, r.gold_lines):
            j = judg[line.line_no]
            got = (j.category, j.defect_code, r.decision.allowed_krw[line.line_no])
            if got != (g.category, g.defect_code, g.allowed_krw):
                out.append({
                    "claim_id": claim.claim_id, "set": claim.set_name, "line_no": line.line_no,
                    "item": line.item, "detail": line.detail,
                    "pred_category": j.category, "gold_category": g.category,
                    "pred_code": j.defect_code, "gold_code": g.defect_code,
                    "pred_allowed": r.decision.allowed_krw[line.line_no], "gold_allowed": g.allowed_krw,
                    "pred_verdict": r.decision.verdict, "gold_verdict": r.gold.verdict,
                    "rationale": j.rationale,
                })
    return out


def _load(set_name: str) -> TestSet:
    """freetext는 테스트셋에서 만든 자유 서술 세트(eval/freetext_set.py)."""
    if set_name == "freetext":
        from eval.freetext_set import build_freetext_set

        return build_freetext_set()
    return load_testset()


def _subset(ts: TestSet, set_name: str) -> list[Claim]:
    return ts.claims if set_name == "freetext" else ts.subset(set_name)


def run_rules(set_name: str, strict: bool) -> tuple[list[ClaimRow], list[dict]]:
    ts = _load(set_name)
    rules = load_rules(strict=strict)
    claims = _subset(ts, set_name)
    rows = [_row(ts, c, rules_decide(c, compute_line_calcs(c, ts.fx, rules), rules)) for c in claims]
    return rows, line_mismatches(ts, claims, rows)


async def run_agent(set_name: str, model: str | None, concurrency: int, limit: int | None):
    from pathfinder.agents.judge.agent import judge_claim
    from pathfinder.llm.observability import flush, setup_langfuse

    setup_langfuse()
    ts = _load(set_name)
    claims = _subset(ts, set_name)[: limit or None]
    sem = asyncio.Semaphore(concurrency)

    async def one(claim: Claim) -> tuple[Decision, dict[str, Any]]:
        calcs = compute_line_calcs(claim, ts.fx)
        async with sem:
            t0 = time.perf_counter()
            try:
                state = await judge_claim(claim, calcs, model=model)
                err = None if state.decision else "submit_decision 없음"
                usage, trace = state.usage, state.tool_trace
                decision = state.decision or escalation_decision(claim, calcs, err)
            except Exception as e:  # noqa: BLE001 — 실패도 결과로 남긴다
                err, usage, trace = f"{type(e).__name__}: {e}", {}, []
                decision = escalation_decision(claim, calcs, err)
            latency = time.perf_counter() - t0
        return decision, {"claim_id": claim.claim_id, "latency_s": latency, "usage": usage,
                          "tool_trace": trace, "error": err}

    results = await asyncio.gather(*(one(c) for c in claims))
    flush()
    rows = [_row(ts, c, d) for c, (d, _) in zip(claims, results)]
    runs = [r for _, r in results]
    return rows, line_mismatches(ts, claims, rows), runs


async def run_agent_verified(
    set_name: str, model: str | None, concurrency: int, limit: int | None,
    threshold: float, fail_on_code_issue: bool,
):
    """C 조건: 판정 에이전트 + 검증자(재판정 최대 2회, 그래도 실패면 담당자확인)."""
    from pathfinder.agents.verifier.evaluator import ClaimVerifier
    from pathfinder.agents.verifier.loop import judge_with_verification
    from pathfinder.llm.observability import flush, setup_langfuse

    setup_langfuse()
    ts = _load(set_name)
    claims = _subset(ts, set_name)[: limit or None]
    verifier = ClaimVerifier(threshold=threshold, fail_on_code_issue=fail_on_code_issue)
    sem = asyncio.Semaphore(concurrency)

    async def one(claim: Claim):
        calcs = compute_line_calcs(claim, ts.fx)
        async with sem:
            t0 = time.perf_counter()
            try:
                r = await judge_with_verification(claim, calcs, verifier, model=model)
                err = r.error
                final = r.decision or escalation_decision(claim, calcs, err or "판정 없음")
                first = r.first_decision or escalation_decision(claim, calcs, err or "판정 없음")
                usage = dict(r.state.usage)
                for v in r.verifications:  # 검증 LLM 비용도 건당 비용에 더한다
                    for k in ("llm_calls", "prompt_tokens", "completion_tokens", "cost_usd"):
                        usage[k] = usage.get(k, 0) + v.usage.get(k, 0)
                    for m, n in v.usage.get("models", {}).items():
                        usage.setdefault("models", {})
                        usage["models"][m] = usage["models"].get(m, 0) + n
                verif = [
                    {"score": v.score, "code_score": v.code_score, "rubric_norm": v.rubric_norm,
                     "hard_fail": v.hard_fail, "passed": v.passed, "n_code_issues": len(v.code_issues),
                     "category_flags": [i.text() for i in v.category_flags],
                     "feedback": v.feedback}
                    for v in r.verifications
                ]
                trace, escalated = r.state.tool_trace, r.escalated
            except Exception as e:  # noqa: BLE001
                err, usage, trace, verif, escalated = f"{type(e).__name__}: {e}", {}, [], [], False
                final = first = escalation_decision(claim, calcs, err)
            latency = time.perf_counter() - t0
        return final, first, {"claim_id": claim.claim_id, "latency_s": latency, "usage": usage,
                              "tool_trace": trace, "error": err, "verifications": verif,
                              "escalated": escalated}

    results = await asyncio.gather(*(one(c) for c in claims))
    flush()
    rows = [_row(ts, c, final) for c, (final, _, _) in zip(claims, results)]
    first_rows = [_row(ts, c, first) for c, (_, first, _) in zip(claims, results)]
    runs = [r for _, _, r in results]
    return rows, line_mismatches(ts, claims, rows), runs, first_rows


def verifier_stats(runs: list[dict], rows: list[ClaimRow], first_rows: list[ClaimRow]) -> dict:
    """검증자 효과: 같은 실행 안의 첫 판정(=B)과 최종 판정(=C) 비교."""
    n_ver = [len(r["verifications"]) for r in runs]
    first_pass = sum(1 for r in runs if r["verifications"] and r["verifications"][0]["passed"])
    first_by_id = {r.claim_id: r for r in first_rows}
    fixed, broken, flagged_wrong, missed_wrong = [], [], [], []
    for r, run in zip(rows, runs):
        f = first_by_id[r.claim_id]
        first_ok = f.decision.verdict == f.gold.verdict and f.decision.total == f.gold.total
        final_ok = r.decision.verdict == r.gold.verdict and r.decision.total == r.gold.total
        if not first_ok and final_ok:
            fixed.append(r.claim_id)
        if first_ok and not final_ok:
            broken.append(r.claim_id)
        if not first_ok and run["verifications"]:
            v0 = run["verifications"][0]
            (flagged_wrong if (not v0["passed"]) else missed_wrong).append(r.claim_id)
    return {
        "first_pass": first_pass,
        "rejudge_distribution": {k: n_ver.count(k + 1) for k in range(3)},
        "escalated": [r["claim_id"] for r in runs if r.get("escalated")],
        "fixed_by_rejudge": fixed,
        "broken_by_rejudge": broken,
        "first_wrong_flagged": flagged_wrong,
        "first_wrong_passed": missed_wrong,
        "first_wrong_with_code_issue": [
            r["claim_id"] for r in runs
            if r["claim_id"] in flagged_wrong + missed_wrong and r["verifications"][0]["n_code_issues"] > 0
        ],
        "category_flagged": [
            r["claim_id"] for r in runs if r["verifications"] and r["verifications"][-1].get("category_flags")
        ],
    }


def run_stats(runs: list[dict]) -> dict:
    lat = sorted(r["latency_s"] for r in runs)
    cost = [r["usage"].get("cost_usd", 0.0) for r in runs]
    calls = [r["usage"].get("llm_calls", 0) for r in runs]
    tools: dict[str, int] = {}
    models: dict[str, int] = {}
    for r in runs:
        for t in r["tool_trace"]:
            tools[t] = tools.get(t, 0) + 1
        for m, n in r["usage"].get("models", {}).items():
            models[m] = models.get(m, 0) + n
    return {
        "n": len(runs),
        "errors": [{"claim_id": r["claim_id"], "error": r["error"]} for r in runs if r["error"]],
        "cost_usd_total": sum(cost),
        "cost_usd_per_claim": sum(cost) / len(runs) if runs else 0,
        "latency_s_mean": statistics.mean(lat) if lat else 0,
        "latency_s_p95": lat[int(0.95 * (len(lat) - 1))] if lat else 0,
        "llm_calls_mean": statistics.mean(calls) if calls else 0,
        "prompt_tokens": sum(r["usage"].get("prompt_tokens", 0) for r in runs),
        "completion_tokens": sum(r["usage"].get("completion_tokens", 0) for r in runs),
        "tool_calls": tools,
        "actual_models": models,
    }


def _pct(x) -> str:
    return "-" if x is None else f"{x * 100:.1f}%"


def render_md(
    title: str, by_set: dict[str, dict], mismatches: list[dict], stats: dict | None = None,
    vstats: dict | None = None, first_metrics: dict | None = None,
) -> str:
    out = [f"# {title}", ""]
    if vstats and first_metrics:
        out += [
            "## 검증자 효과 (같은 실행의 첫 판정 → 최종 판정)",
            "",
            f"- 판정 정확도: {_pct(first_metrics['verdict_accuracy'])} → {_pct(by_set['전체']['verdict_accuracy'])}",
            f"- 잘못된 승인: {first_metrics['false_approvals']} → {by_set['전체']['false_approvals']}, "
            f"잘못된 정정요청: {first_metrics['false_corrections']} → {by_set['전체']['false_corrections']}",
            f"- 인정 총액 정확 일치: {_pct(first_metrics['total_exact_rate'])} → {_pct(by_set['전체']['total_exact_rate'])}, "
            f"과지급 {first_metrics['over_payment_krw']:,}원 → {by_set['전체']['over_payment_krw']:,}원",
            f"- 담당자확인 비율: {_pct(first_metrics['staff_check_ratio'])} → {_pct(by_set['전체']['staff_check_ratio'])}",
            f"- 첫 검증 통과: {vstats['first_pass']}건, 검증 횟수 분포(1/2/3회): {vstats['rejudge_distribution']}",
            f"- 재판정 후에도 실패해 담당자확인: {len(vstats['escalated'])}건 {vstats['escalated'] or ''}",
            f"- 첫 판정이 틀린 건 중 검증자가 실패 처리: {vstats['first_wrong_flagged'] or '없음'}",
            f"- 첫 판정이 틀렸는데 검증 통과: {vstats['first_wrong_passed'] or '없음'} "
            f"(이 중 코드 검증 불일치가 있던 건: {vstats['first_wrong_with_code_issue'] or '없음'})",
            f"- 재판정으로 고쳐진 건: {vstats['fixed_by_rejudge'] or '없음'}, 재판정으로 나빠진 건: {vstats['broken_by_rejudge'] or '없음'}",
            f"- 분류 확인 필요 표시(재판정 없이 담당자에게): {len(vstats.get('category_flagged', []))}건 {vstats.get('category_flagged') or ''}",
            "",
        ]
    if stats:
        out += [
            "## 실행",
            "",
            f"- 건당 비용: ${stats['cost_usd_per_claim']:.5f} (총 ${stats['cost_usd_total']:.4f})",
            f"- 지연: 평균 {stats['latency_s_mean']:.1f}초, p95 {stats['latency_s_p95']:.1f}초",
            f"- LLM 호출: 건당 평균 {stats['llm_calls_mean']:.2f}회, 토큰 입력 {stats['prompt_tokens']:,} / 출력 {stats['completion_tokens']:,}",
            f"- 실제 응답 모델(LLM 호출 수): {stats['actual_models']}",
            f"- 도구 호출: {stats['tool_calls']}",
            f"- 판정 실패(담당자확인으로 넘김): {len(stats['errors'])}건 {stats['errors'] or ''}",
            "",
        ]
    for name, m in by_set.items():
        out += [
            f"## {name} ({m['n_claims']}건, 항목 {m['n_lines']}줄)",
            "",
            f"- 판정 정확도: {_pct(m['verdict_accuracy'])} ({m['verdict_correct']}/{m['n_claims']})",
            f"- 잘못된 승인: {m['false_approvals']}건 {m['false_approval_ids'] or ''}",
            f"- 잘못된 정정요청: {m['false_corrections']}건 {m['false_correction_ids'] or ''}",
            f"- 담당자확인 누락: {len(m['missed_escalation_ids'])}건 {m['missed_escalation_ids'] or ''}",
            f"- 담당자확인 비율: {_pct(m['staff_check_ratio'])}",
            f"- 결함 유형 일치: {m['defect_set_match']}/{m['n_claims']}",
            f"- 항목 분류 정확도: {_pct(m['category_accuracy'])}",
            f"- 항목 인정 금액 일치: {_pct(m['line_allowed_exact'])}",
            f"- 인정 총액 정확 일치: {_pct(m['total_exact_rate'])} (D6 건 제외 {_pct(m['total_exact_rate_excl_d6'])})",
            f"- 인정 총액 오차 합: {m['total_abs_error_krw']:,}원 (과지급 {m['over_payment_krw']:,}원, 과소지급 {m['under_payment_krw']:,}원)",
            f"- 근거 인용 정확도: {_pct(m['citation_accuracy'])}",
            "- 결함 코드별 precision / recall: "
            + ", ".join(
                f"{c} {_pct(m['defect_code_pr'][c]['precision'])}/{_pct(m['defect_code_pr'][c]['recall'])}"
                for c in CODES
            ),
            "",
        ]
    if mismatches:
        out += ["## 정답과 다른 항목 (예측/정답)", ""]
        for x in mismatches:
            out.append(
                f"- {x['claim_id']} #{x['line_no']} [{x['item']}] {x['detail']}: "
                f"분류 {x['pred_category']}/{x['gold_category']}, 코드 {x['pred_code'] or '-'}/{x['gold_code'] or '-'}, "
                f"인정 {x['pred_allowed']:,}/{x['gold_allowed']:,}, 판정 {x['pred_verdict']}/{x['gold_verdict']}"
                + (f" | 근거: {x['rationale']}" if x.get("rationale") and x["pred_code"] != x["gold_code"] else "")
            )
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="rules", choices=["rules", "llm", "agent", "agent+verifier"])
    ap.add_argument("--set", default="all", choices=["all", "basic", "hard", "freetext"])
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--model", default=None)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--threshold", type=float, default=0.7)
    ap.add_argument("--prd-rule", action="store_true",
                    help="비교용: 처음 PRD 규칙(임계값 + 승인 하드 실패만). 기본은 코드 불일치 시 실패")
    args = ap.parse_args()

    stats = vstats = first_metrics = None
    runs: list[dict] = []
    if args.mode == "rules":
        rows, mismatches = run_rules(args.set, args.strict)
        tag = f"rules{'-strict' if args.strict else ''}_{args.set}"
        label = f"rules 모드 ({'PRD 키워드만' if args.strict else '내역 키워드 포함'}, {args.set})"
    elif args.mode == "agent":
        from pathfinder.llm.model_selector import ModelSelector, TaskType

        model = args.model or ModelSelector().select(TaskType.ORCHESTRATION).model
        rows, mismatches, runs = asyncio.run(run_agent(args.set, model, args.concurrency, args.limit))
        stats = run_stats(runs)
        tag = f"agent_{model.replace('/', '-')}_{args.set}"
        label = f"B 조건: 판정 에이전트, 검증자 없음 ({model}, {args.set})"
    elif args.mode == "agent+verifier":
        from pathfinder.llm.model_selector import ModelSelector, TaskType

        model = args.model or ModelSelector().select(TaskType.ORCHESTRATION).model
        vmodel = ModelSelector().select(TaskType.EVALUATION).model
        rows, mismatches, runs, first_rows = asyncio.run(run_agent_verified(
            args.set, model, args.concurrency, args.limit, args.threshold, not args.prd_rule))
        stats = run_stats(runs)
        vstats = verifier_stats(runs, rows, first_rows)
        first_metrics = compute_metrics(first_rows, load_rules())
        variant = "-prdrule" if args.prd_rule else ""
        tag = f"verifier{variant}_t{args.threshold}_{model.replace('/', '-')}_{args.set}"
        label = (f"C 조건: 판정 에이전트 + 검증자 (판정 {model}, 검증 {vmodel}, 임계값 {args.threshold}"
                 f"{', PRD 규칙(코드 불일치 허용)' if args.prd_rule else ', 코드 불일치 시 실패'}, {args.set})")
    else:
        raise SystemExit(f"--mode {args.mode} 는 이후 마일스톤에서 구현합니다.")
    if args.mode != "rules":
        from pathfinder.agents.judge.agent import blind_enabled

        if blind_enabled():  # 칸 가림 분류 사용 (2026-12-16). PF_BLIND=0 이면 이전 방식
            tag = tag.replace(f"_{args.set}", f"_blind_{args.set}")
            label += " + 칸 가림 분류"

    rules = load_rules(strict=args.strict)
    by_set = {"전체": compute_metrics(rows, rules)}
    if args.set == "all":
        for name in ("기본", "고난도"):
            sub = [r for r in rows if r.set_name == name]
            if sub:
                by_set[name] = compute_metrics(sub, rules)

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    base = REPORTS_DIR / f"{tag}_{stamp}"
    with open(f"{base}.json", "w", encoding="utf-8") as f:
        json.dump({"mode": args.mode, "strict": args.strict, "set": args.set, "metrics": by_set,
                   "run_stats": stats, "verifier_stats": vstats,
                   "first_decision_metrics": first_metrics, "mismatches": mismatches}, f, ensure_ascii=False, indent=2, default=str)
    md = render_md(f"{label} {stamp}", by_set, mismatches, stats, vstats, first_metrics)
    with open(f"{base}.md", "w", encoding="utf-8") as f:
        f.write(md)
    with open(f"{base}_claims.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["claim_id", "set", "pred_verdict", "gold_verdict", "pred_total", "gold_total",
                    "pred_defects", "gold_defects"])
        for r in rows:
            w.writerow([r.claim_id, r.set_name, r.decision.verdict, r.gold.verdict, r.decision.total,
                        r.gold.total, " ".join(sorted(r.decision.defect_codes())), r.gold.defect_types])
    if runs:  # 판정 원본 (M3 검증자·오류 주입에서 재사용)
        by_id = {r.claim_id: r for r in rows}
        with open(f"{base}_decisions.jsonl", "w", encoding="utf-8") as f:
            for run in runs:
                rec = {**run, "decision": by_id[run["claim_id"]].decision.model_dump(mode="json")}
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    print(md)
    print(f"saved: {base}.json / .md / _claims.csv" + (" / _decisions.jsonl" if runs else ""))


if __name__ == "__main__":
    main()
