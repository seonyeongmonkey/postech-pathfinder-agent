"""평가 실행: 테스트셋 100건을 조건별로 판정하고 정답과 비교한다 (CLAUDE.md 12장).

    python -m eval.run_eval --mode rules [--set all|basic|hard] [--strict]

--mode rules        결정적 코드만 (LLM 없음)
--mode llm|agent|agent+verifier   M2 이후 구현
--strict            rules.yaml 의 내역 키워드 분류(detail_keywords)를 끄고 PRD 국내 교통 키워드만 쓴다
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime

from eval.metrics import CODES, ClaimRow, compute_metrics
from pathfinder.domain.decision import rules_decide
from pathfinder.domain.rules import load_rules
from pathfinder.parsers.testset import load_testset
from pathfinder.settings import REPORTS_DIR
from pathfinder.tools.inspect_lines import compute_line_calcs


def run_rules(set_name: str, strict: bool) -> tuple[list[ClaimRow], list[dict]]:
    ts = load_testset()
    rules = load_rules(strict=strict)
    rows: list[ClaimRow] = []
    mismatches: list[dict] = []
    for claim in ts.subset(set_name):
        calcs = compute_line_calcs(claim, ts.fx, rules)
        d = rules_decide(claim, calcs, rules)
        gold = ts.gold_claims[claim.claim_id]
        gold_lines = [ts.gold_lines[(claim.claim_id, l.line_no)] for l in claim.lines]
        rows.append(ClaimRow(claim.claim_id, claim.set_name or "", d, gold, gold_lines))
        judg = {j.line_no: j for j in d.lines}
        for line, g in zip(claim.lines, gold_lines):
            j = judg[line.line_no]
            if (j.category, j.defect_code, d.allowed_krw[line.line_no]) != (g.category, g.defect_code, g.allowed_krw):
                mismatches.append({
                    "claim_id": claim.claim_id, "set": claim.set_name, "line_no": line.line_no,
                    "item": line.item, "detail": line.detail,
                    "pred_category": j.category, "gold_category": g.category,
                    "pred_code": j.defect_code, "gold_code": g.defect_code,
                    "pred_allowed": d.allowed_krw[line.line_no], "gold_allowed": g.allowed_krw,
                    "pred_verdict": d.verdict, "gold_verdict": gold.verdict,
                })
    return rows, mismatches


def _pct(x) -> str:
    return "-" if x is None else f"{x * 100:.1f}%"


def render_md(title: str, by_set: dict[str, dict], mismatches: list[dict]) -> str:
    out = [f"# {title}", ""]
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
        out += ["## 정답과 다른 항목", ""]
        for x in mismatches:
            out.append(
                f"- {x['claim_id']} #{x['line_no']} [{x['item']}] {x['detail']}: "
                f"분류 {x['pred_category']}/{x['gold_category']}, 코드 {x['pred_code'] or '-'}/{x['gold_code'] or '-'}, "
                f"인정 {x['pred_allowed']:,}/{x['gold_allowed']:,}, 판정 {x['pred_verdict']}/{x['gold_verdict']} (예측/정답)"
            )
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="rules", choices=["rules", "llm", "agent", "agent+verifier"])
    ap.add_argument("--set", default="all", choices=["all", "basic", "hard"])
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()
    if args.mode != "rules":
        raise SystemExit(f"--mode {args.mode} 는 M2 이후에 구현합니다.")

    rows, mismatches = run_rules(args.set, args.strict)
    rules = load_rules(strict=args.strict)
    by_set = {"전체": compute_metrics(rows, rules)}
    for name in ("기본", "고난도"):
        sub = [r for r in rows if r.set_name == name]
        if sub and args.set == "all":
            by_set[name] = compute_metrics(sub, rules)

    tag = f"rules{'-strict' if args.strict else ''}_{args.set}"
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    base = REPORTS_DIR / f"{tag}_{stamp}"
    title = f"rules 모드 결과 ({'PRD 키워드만' if args.strict else '내역 키워드 포함'}, {args.set}, {stamp})"
    with open(f"{base}.json", "w", encoding="utf-8") as f:
        json.dump({"mode": "rules", "strict": args.strict, "set": args.set, "metrics": by_set,
                   "mismatches": mismatches}, f, ensure_ascii=False, indent=2, default=str)
    md = render_md(title, by_set, mismatches)
    with open(f"{base}.md", "w", encoding="utf-8") as f:
        f.write(md)
    with open(f"{base}_claims.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["claim_id", "set", "pred_verdict", "gold_verdict", "pred_total", "gold_total",
                    "pred_defects", "gold_defects"])
        for r in rows:
            w.writerow([r.claim_id, r.set_name, r.decision.verdict, r.gold.verdict, r.decision.total,
                        r.gold.total, " ".join(sorted(r.decision.defect_codes())), r.gold.defect_types])
    print(md)
    print(f"saved: {base}.json / .md / _claims.csv")


if __name__ == "__main__":
    main()
