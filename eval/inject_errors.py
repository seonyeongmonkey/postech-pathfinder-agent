"""오류 주입 실험: 정답 판정을 일부러 오염시킨 뒤 검증자가 잡아내는 비율(적발률)을 잰다 (CLAUDE.md 12장).

정답 판정은 rules 모드 판정을 쓴다(100건 모두 정답과 일치). 오염 유형
- drop_defect   : 결함이 있는 항목 하나의 결함 코드를 지운다 (과지급 방향)
- force_approve : 모든 항목의 결함 코드를 지워 승인으로 만든다 (잘못된 승인)
- flip_to_supported : 미지원 항목 하나를 참가비로 바꾸고 결함 없음으로 둔다 (분류 오류, 과지급)
- flip_to_unsupported : 지원 항목 하나를 기타로 바꾸고 D1을 붙인다 (분류 오류, 과소지급)

검증 규칙 두 가지를 같이 본다: PRD 규칙(임계값 + 승인 하드 실패)과 '코드 불일치 시 실패'.
점수는 LLM 루브릭 포함(--no-llm 이면 코드 검증만).

    python -m eval.inject_errors [--per-type 25] [--no-llm] [--threshold 0.7]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
from datetime import datetime

from pathfinder.agents.verifier.evaluator import ClaimVerifier
from pathfinder.domain.decision import compute_allowed, rules_decide
from pathfinder.domain.models import Claim, Decision, LineCalc
from pathfinder.parsers.testset import load_testset
from pathfinder.settings import REPORTS_DIR
from pathfinder.tools.inspect_lines import compute_line_calcs

SUPPORTED = {"참가비", "항공료", "숙박비", "보험료", "국내교통비"}


def corrupt(kind: str, claim: Claim, calcs: dict[int, LineCalc], d: Decision, rng: random.Random) -> Decision | None:
    lines = [j.model_copy() for j in d.lines]
    if kind == "drop_defect":
        cands = [j for j in lines if j.defect_code and j.defect_code != "D6"]
        if not cands:
            return None
        j = rng.choice(cands)
        j.defect_code, j.clause_ids, j.message = "", [], ""
    elif kind == "force_approve":
        if not any(j.defect_code for j in lines):
            return None
        for j in lines:
            j.defect_code, j.clause_ids, j.message = "", [], ""
    elif kind == "flip_to_supported":
        cands = [j for j in lines if j.category not in SUPPORTED]
        if not cands:
            return None
        j = rng.choice(cands)
        j.category, j.defect_code, j.clause_ids, j.message = "참가비", "", [], ""
    elif kind == "flip_to_unsupported":
        cands = [j for j in lines if j.category in SUPPORTED and not j.defect_code]
        if not cands:
            return None
        j = rng.choice(cands)
        j.category, j.defect_code, j.clause_ids = "기타", "D1", ["PF-R1"]
        j.message = "지원 대상이 아닙니다."
    else:
        raise ValueError(kind)
    return compute_allowed(claim, calcs, lines, summary=f"오염: {kind}")


async def main_async(per_type: int, use_llm: bool, threshold: float, seed: int) -> dict:
    ts = load_testset()
    rng = random.Random(seed)
    verifier = ClaimVerifier(threshold=threshold, use_llm=use_llm)
    kinds = ["drop_defect", "force_approve", "flip_to_supported", "flip_to_unsupported"]
    cases = []
    for kind in kinds:
        pool = ts.claims[:]
        rng.shuffle(pool)
        n = 0
        for claim in pool:
            if n >= per_type:
                break
            calcs = compute_line_calcs(claim, ts.fx)
            good = rules_decide(claim, calcs)
            bad = corrupt(kind, claim, calcs, good, rng)
            if bad is None:
                continue
            cases.append((kind, claim, calcs, good, bad))
            n += 1

    sem = asyncio.Semaphore(8)

    async def one(case):
        kind, claim, calcs, good, bad = case
        async with sem:
            v_bad = await verifier.evaluate(claim, calcs, bad)
        return {
            "kind": kind, "claim_id": claim.claim_id,
            "verdict_good": good.verdict, "verdict_bad": bad.verdict,
            "over_payment": max(0, bad.total - good.total),
            "score": v_bad.score, "code_score": v_bad.code_score, "rubric_norm": v_bad.rubric_norm,
            "hard_fail": v_bad.hard_fail, "n_code_issues": len(v_bad.code_issues),
            "caught_prd": (not v_bad.hard_fail and v_bad.score >= threshold) is False,
            "caught_strict": v_bad.hard_fail or v_bad.score < threshold or bool(v_bad.code_issues),
            "staff_flagged": bool(v_bad.category_flags),  # 재판정 없이 담당자에게 '분류 확인 필요' 표시
        }

    results = await asyncio.gather(*(one(c) for c in cases))

    # 오탐(정상 판정을 실패 처리) 확인: 오염 전 정답 판정
    async def clean(claim):
        calcs = compute_line_calcs(claim, ts.fx)
        async with sem:
            v = await verifier.evaluate(claim, calcs, rules_decide(claim, calcs))
        return {"claim_id": claim.claim_id, "score": v.score, "fail_prd": not v.passed,
                "fail_strict": not v.passed or bool(v.code_issues)}

    clean_ids = sorted({c[1].claim_id for c in cases})
    by_id = {c.claim_id: c for c in ts.claims}
    clean_results = await asyncio.gather(*(clean(by_id[i]) for i in clean_ids))

    summary = {}
    for kind in kinds:
        rs = [r for r in results if r["kind"] == kind]
        if not rs:
            continue
        summary[kind] = {
            "n": len(rs),
            "caught_prd": sum(r["caught_prd"] for r in rs),
            "caught_strict": sum(r["caught_strict"] for r in rs),
            "hard_fail": sum(r["hard_fail"] for r in rs),
            "became_approval": sum(r["verdict_bad"] == "승인" for r in rs),
            "approval_caught_prd": sum(r["caught_prd"] for r in rs if r["verdict_bad"] == "승인"),
            "mean_score": sum(r["score"] for r in rs) / len(rs),
            "over_payment_missed_prd": sum(r["over_payment"] for r in rs if not r["caught_prd"]),
            "over_payment_missed_strict": sum(r["over_payment"] for r in rs if not r["caught_strict"]),
            "staff_flagged": sum(r.get("staff_flagged", False) for r in rs if not r["caught_strict"]),
        }
    return {
        "per_type": per_type, "use_llm": use_llm, "threshold": threshold, "seed": seed,
        "summary": summary,
        "clean": {"n": len(clean_results),
                  "false_alarm_prd": sum(r["fail_prd"] for r in clean_results),
                  "false_alarm_strict": sum(r["fail_strict"] for r in clean_results),
                  "mean_score": sum(r["score"] for r in clean_results) / max(1, len(clean_results))},
        "cases": results,
    }


NAMES = {"drop_defect": "결함 코드 삭제", "force_approve": "승인으로 바꾸기",
         "flip_to_supported": "미지원→지원 분류", "flip_to_unsupported": "지원→미지원 분류"}


def render(res: dict) -> str:
    out = [f"# 오류 주입 실험 (임계값 {res['threshold']}, LLM 루브릭 {'포함' if res['use_llm'] else '제외'}, seed {res['seed']})", ""]
    out.append("적발 = 검증 실패 처리. PRD 규칙 = 점수 < 임계값 또는 승인 하드 실패. 엄격 규칙 = PRD 규칙 + 코드 불일치 1개 이상.")
    out.append("")
    for kind, s in res["summary"].items():
        out += [
            f"## {NAMES[kind]} ({s['n']}건)",
            "",
            f"- 적발: PRD 규칙 {s['caught_prd']}/{s['n']}, 엄격 규칙 {s['caught_strict']}/{s['n']}",
            f"- 오염 후 승인이 된 건 {s['became_approval']}건 중 PRD 규칙 적발 {s['approval_caught_prd']}건 (하드 실패 {s['hard_fail']}건)",
            f"- 평균 점수 {s['mean_score']:.3f}",
            f"- 놓친 건의 과지급 합: PRD 규칙 {s['over_payment_missed_prd']:,}원, 엄격 규칙 {s['over_payment_missed_strict']:,}원",
            f"- 엄격 규칙이 통과시켰지만 담당자에게 '분류 확인 필요'로 표시된 건: {s.get('staff_flagged', 0)}건",
            "",
        ]
    c = res["clean"]
    out += [
        f"## 오탐 (오염 전 정답 판정 {c['n']}건)",
        "",
        f"- 실패 처리된 정답 판정: PRD 규칙 {c['false_alarm_prd']}건, 엄격 규칙 {c['false_alarm_strict']}건, 평균 점수 {c['mean_score']:.3f}",
        "",
    ]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-type", type=int, default=25)
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--threshold", type=float, default=0.7)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    from pathfinder.llm.observability import flush, setup_langfuse

    setup_langfuse()
    res = asyncio.run(main_async(args.per_type, not args.no_llm, args.threshold, args.seed))
    flush()
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    base = REPORTS_DIR / f"inject_errors_{'llm' if not args.no_llm else 'code'}_t{args.threshold}_{stamp}"
    with open(f"{base}.json", "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2, default=str)
    md = render(res)
    with open(f"{base}.md", "w", encoding="utf-8") as f:
        f.write(md)
    print(md)
    print(f"saved: {base}.json / .md")


if __name__ == "__main__":
    main()
