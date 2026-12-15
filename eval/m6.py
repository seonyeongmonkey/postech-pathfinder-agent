"""M6 평가 보고: 조건 비교, 품질 손실, 사람 검토 시뮬레이션, 사전 점검(shift-left) 시뮬레이션, 파레토, p-chart, 임계값 스윕.

    python -m eval.m6            # eval/reports/summary.md 와 그림(m6_*.png)을 만든다

LLM을 부르지 않는다. eval/reports 에 저장된 실행 결과(claims.csv, decisions.jsonl)를 읽어 계산한다.
보고서에서 '측정'(테스트셋 실행 결과)과 '가정·시뮬레이션'(loss.yaml, 아래 ASSUMED_* 값)을 항상 구분해 쓴다.
"""

from __future__ import annotations

import csv
import json
import random
from dataclasses import dataclass
from pathlib import Path

from eval.freetext_set import build_freetext_set
from eval.loss import ClaimOutcome, LossParams, corrections_for, lead_time_days
from pathfinder.domain.rules import load_rules
from pathfinder.parsers.testset import TestSet, load_testset

REPORTS = Path(__file__).resolve().parent / "reports"
SEED = 20261216

# ── 가정값 (모두 가정. 담당자 논의·섀도 런으로 갱신) ─────────────────────────
# 사람 검토자가 결함 한 줄을 놓칠 확률. 인터뷰의 '어렵다/번거롭다'를 크기 순서로만 반영한 가상 시나리오다.
ASSUMED_HUMAN_MISS = {
    "D1": 0.03,   # 식비 등 칸 이름으로 드러나는 미지원 항목 (쉬움)
    "D1_hidden": 0.30,  # 지원 칸에 적힌 미지원 내역 (칸 이름을 믿으면 놓침, 자유 서술 세트)
    "D2": 0.15,   # 개인 일정 숙박 (인터뷰: 가장 어려운 판단)
    "D3": 0.02,   # 증빙 누락
    "D4": 0.10,   # 금액·환율 불일치 (인터뷰: 결제일 환율 찾기가 번거로움)
    "D5": 0.10,   # 중복 영수증
}
ASSUMED_HUMAN_FALSE_FLAG = 0.0      # 사람이 정상 줄을 결함으로 잘못 보는 확률 (보수적으로 0: 사람에게 유리)
ASSUMED_PRECHECK = {"adoption": 0.6, "fix_rate": 0.8}   # 사전 점검 사용률, 지적받은 결함을 제출 전에 고치는 비율
ASSUMED_BASE_CORRECTIONS = 1.5      # 인터뷰: 정정 1~2회/건의 가운데 값
ASSUMED_WEEKLY_N = 20               # p-chart 주당 신청 건수 (가상)


# ── 실행 결과 읽기 ──────────────────────────────────────────────────────
def latest(pattern: str) -> Path | None:
    files = sorted(REPORTS.glob(pattern))
    return files[-1] if files else None


def read_outcomes(csv_path: Path) -> list[ClaimOutcome]:
    out = []
    with open(csv_path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            pt, gt = int(r["pred_total"]), int(r["gold_total"])
            approved = r["pred_verdict"] == "승인"   # 금액 오차는 승인으로 나갈 때만 실제 손실이 된다
            out.append(ClaimOutcome(
                r["claim_id"], r["pred_verdict"], r["gold_verdict"],
                overpaid=max(0, pt - gt) if approved else 0, underpaid=max(0, gt - pt) if approved else 0,
            ))
    return out


@dataclass
class Row:
    name: str
    n: int
    accuracy: float          # 판정 정확도 (초안 기준)
    accuracy_hitl: float     # 담당자확인 건을 담당자가 정답대로 처리한 뒤 (D 조건)
    false_approvals: int
    false_corrections: int
    escalated: int
    overpaid: int
    underpaid: int
    staff_min_per_claim: float
    lead_time: float
    cost_usd: float | None = None
    latency_s: float | None = None


def loss_row(name: str, outs: list[ClaimOutcome], p: LossParams, human: bool = False, stats: dict | None = None) -> Row:
    n = len(outs)
    fa = sum(o.pred == "승인" and o.gold != "승인" for o in outs)
    fc = sum(o.pred == "정정요청" and o.gold == "승인" for o in outs)
    esc = sum(o.pred == "담당자확인" for o in outs)
    correct = sum(o.pred == o.gold for o in outs)
    resolved = sum(o.pred == "담당자확인" and o.gold != "담당자확인" for o in outs)
    staff = 0.0
    for o in outs:
        # 사람 단독과 담당자확인 건은 처음부터 다 본다(30분). 초안이 있는 건은 확인만 한다(10분, 가정).
        review = p.baseline_review_min if (human or o.pred == "담당자확인") else p.agent_assisted_review_min
        staff += review + corrections_for(o) * p.staff_correction_min
    staff += fa * p.recovery_min
    lt = sum(lead_time_days(corrections_for(o), p) for o in outs) / n
    return Row(name, n, correct / n, (correct + resolved) / n, fa, fc, esc,
               sum(o.overpaid for o in outs), sum(o.underpaid for o in outs), staff / n, lt,
               (stats or {}).get("cost_usd_per_claim"), (stats or {}).get("latency_s_mean"))


def run_stats(csv_path: Path) -> dict:
    j = Path(str(csv_path).replace("_claims.csv", ".json"))
    return (json.loads(j.read_text(encoding="utf-8")).get("run_stats") or {}) if j.exists() else {}


# ── 사람 검토 시뮬레이션 (가상 시나리오) ────────────────────────────────────
@dataclass
class HumanSim:
    k: float
    false_approvals: float
    overpaid: float
    staff_min_per_claim: float
    fa_p95: float


def simulate_human(ts: TestSet, p: LossParams, k: float = 1.0, hidden: bool = False, runs: int = 2000) -> HumanSim:
    """사람이 결함 줄마다 독립적으로 k × ASSUMED_HUMAN_MISS 확률로 놓친다고 본 몬테카를로.

    놓친 줄은 신청 금액 그대로 나간다(과지급 = 신청 − 정답 인정). 신청건의 결함을 모두 놓치면 잘못된 승인이다.
    D6(규칙 미정)은 사람이 직접 정하는 것이므로 오류로 세지 않는다. hidden=True 는 자유 서술 세트(D1이 지원 칸에 숨음).
    """
    rules = load_rules()
    rng = random.Random(SEED)
    cases = []
    for c in ts.claims:
        g = ts.gold_claims[c.claim_id]
        if g.verdict != "정정요청":
            continue
        defects = []   # (놓칠 확률, 놓쳤을 때 과지급)
        for l in c.lines:
            gl = ts.gold_lines[(c.claim_id, l.line_no)]
            if gl.defect_code and gl.defect_code != "D6":
                key = "D1_hidden" if (hidden and gl.defect_code == "D1") else gl.defect_code
                defects.append((ASSUMED_HUMAN_MISS[key], max(0, l.claimed_krw - gl.allowed_krw)))
        if c.schedule_changed and c.reason_doc is False:
            defects.append((ASSUMED_HUMAN_MISS["D3"], 0))
        if g.subtotal > rules.limit_krw:
            defects.append((ASSUMED_HUMAN_MISS["D5"], g.subtotal - rules.limit_krw))
        if defects:
            cases.append(defects)
    n = len(ts.claims)
    n_corr_gold = sum(ts.gold_claims[c.claim_id].verdict == "정정요청" for c in ts.claims)
    fas, overs, mins = [], [], []
    for _ in range(runs):
        fa = over = 0
        for defects in cases:
            missed = [rng.random() < min(1.0, k * pm) for pm, _ in defects]
            over += sum(o for m, (_, o) in zip(missed, defects) if m)
            fa += all(missed)
        fas.append(fa)
        overs.append(over)
        mins.append((n * p.baseline_review_min + (n_corr_gold - fa) * p.staff_correction_min + fa * p.recovery_min) / n)
    fas.sort()
    return HumanSim(k, sum(fas) / runs, sum(overs) / runs, sum(mins) / runs, fas[int(runs * 0.95)])


# ── 사전 점검(shift-left) 시뮬레이션 ─────────────────────────────────────
def detection_recall(outs: list[ClaimOutcome]) -> float:
    """측정값: 고쳐야 할 신청(정답 정정요청) 중 에이전트가 승인하지 않고 걸러 낸 비율."""
    bad = [o for o in outs if o.gold == "정정요청"]
    return sum(o.pred != "승인" for o in bad) / len(bad) if bad else 0.0


def precheck(c0: float, adoption: float, recall: float, fix: float, p: LossParams) -> dict:
    c1 = c0 * (1 - adoption * recall * fix)
    return {"corrections": c1, "lead_time": lead_time_days(c1, p),  # 선형이라 평균 횟수를 그대로 넣어도 된다
            "staff_min_human": p.baseline_review_min + c1 * p.staff_correction_min,
            "staff_min_agent": p.agent_assisted_review_min + c1 * p.staff_correction_min}


# ── 임계값 스윕 (저장된 첫 판정의 검증 점수로 오프라인 재계산) ────────────────
def sweep(decisions: Path, csv_first_gold: dict[str, str]) -> list[dict]:
    recs = [json.loads(l) for l in open(decisions, encoding="utf-8")]
    rows = []
    for t in (0.5, 0.6, 0.7, 0.8, 0.9):
        for rule in ("점수만", "점수+코드"):
            passed = failed = 0
            for r in recs:
                v = (r.get("verifications") or [None])[0]
                if not v:
                    continue
                ok = v["score"] >= t and not v["hard_fail"] and (rule == "점수만" or v["n_code_issues"] == 0)
                passed += ok
                failed += not ok
            rows.append({"t": t, "rule": rule, "pass": passed, "rejudge": failed})
    return rows


# ── 그림 ─────────────────────────────────────────────────────────────
BLUE, GRAY, ORANGE, INK, MUTE = "#257de0", "#b8b8b8", "#f47230", "#191919", "#666666"


def _plt():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    for f in ("C:/Windows/Fonts/malgun.ttf", "C:/Windows/Fonts/malgunbd.ttf"):
        if Path(f).exists():
            font_manager.fontManager.addfont(f)
            plt.rcParams["font.family"] = "Malgun Gothic"
    plt.rcParams.update({"axes.unicode_minus": False, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.edgecolor": GRAY, "axes.labelcolor": MUTE, "xtick.color": MUTE, "ytick.color": MUTE,
                         "axes.grid": True, "grid.color": "#ececec", "axes.axisbelow": True, "figure.dpi": 150,
                         "axes.titlesize": 12, "axes.titleweight": "bold", "axes.titlelocation": "left"})
    return plt


def fig_pareto(ts: TestSet, path: Path) -> list[tuple[str, int]]:
    plt = _plt()
    names = {"D1": "D1 미포함 항목", "D2": "D2 개인 일정 숙박", "D3": "D3 증빙 누락", "D4": "D4 금액·환율",
             "D5": "D5 중복·한도", "D6": "D6 규칙 미정"}
    cnt: dict[str, int] = {}
    for gl in ts.gold_lines.values():
        if gl.defect_code:
            cnt[gl.defect_code] = cnt.get(gl.defect_code, 0) + 1
    items = sorted(cnt.items(), key=lambda x: -x[1])
    tot = sum(v for _, v in items)
    fig, ax = plt.subplots(figsize=(7, 3.6))
    xs = [names[k] for k, _ in items]
    ax.bar(xs, [v for _, v in items], color=BLUE, width=0.6)
    cum = 0
    for i, (_, v) in enumerate(items):
        cum += v
        ax.text(i, v + 0.6, f"{v}건 (누적 {cum / tot:.0%})", ha="center", fontsize=8, color=INK)
    ax.set_ylabel("결함 줄 수")
    ax.set_title("결함 유형 파레토 (합성 테스트셋 100건: 설계한 분포, 실제 발견 아님)")
    ax.tick_params(axis="x", labelsize=8)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return items


def fig_pchart(p_before: float, p_after: float, path: Path) -> dict:
    """주별 정정 발생률 p-chart. 개선 전 12주로 관리 한계를 정하고 개선 후 12주를 같은 한계에 찍는다(시뮬레이션)."""
    plt = _plt()
    rng = random.Random(SEED)
    n = ASSUMED_WEEKLY_N
    ps = [sum(rng.random() < p_before for _ in range(n)) / n for _ in range(12)]
    ps += [sum(rng.random() < p_after for _ in range(n)) / n for _ in range(12)]
    pbar = sum(ps[:12]) / 12
    sd = (pbar * (1 - pbar) / n) ** 0.5
    ucl, lcl = min(1, pbar + 3 * sd), max(0, pbar - 3 * sd)
    fig, ax = plt.subplots(figsize=(7, 3.6))
    wk = list(range(1, 25))
    ax.plot(wk[:12], ps[:12], color=MUTE, lw=2, marker="o", ms=5, label="개선 전")
    ax.plot(wk[12:], ps[12:], color=BLUE, lw=2, marker="o", ms=5, label="사전 점검 도입 후")
    for y, lab in ((ucl, f"UCL {ucl:.2f}"), (pbar, f"중심선 {pbar:.2f}"), (lcl, f"LCL {lcl:.2f}")):
        ax.axhline(y, color=ORANGE if lab[0] != "중" else GRAY, lw=1, ls="--")
        ax.text(24.4, y + 0.012, lab, fontsize=8, va="bottom", color=MUTE)
    ax.axvline(12.5, color=GRAY, lw=1)
    ax.set_xlim(0.5, 27)
    ax.set_ylim(0, 1.05)
    ax.set_xlabel("주")
    ax.set_ylabel("정정이 발생한 신청 비율 p")
    ax.set_title(f"정정 발생률 p-chart (시뮬레이션, 주당 {n}건 가정)")
    ax.legend(frameon=False, fontsize=8, loc="lower left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    below = sum(x < lcl for x in ps[12:])
    return {"pbar": pbar, "ucl": ucl, "lcl": lcl, "after_mean": sum(ps[12:]) / 12, "below_lcl": below}


def fig_human(sims: list[HumanSim], agent_fa: int, n_bad: int, path: Path, title: str) -> None:
    plt = _plt()
    fig, ax = plt.subplots(figsize=(7, 3.6))
    ks = [s.k for s in sims]
    ax.plot(ks, [s.false_approvals for s in sims], color=MUTE, lw=2, marker="o", ms=5, label="사람 단독 (가정한 누락률 × 배수)")
    ax.axhline(agent_fa, color=BLUE, lw=2, label=f"에이전트 + 검증자 (측정: {agent_fa}건)")
    for s in sims:
        ax.text(s.k, s.false_approvals + 0.12, f"{s.false_approvals:.1f}", ha="center", fontsize=8, color=INK)
    ax.set_xlabel("사람 누락률 배수 (1 = 기본 가정)")
    ax.set_ylabel(f"잘못된 승인 (고쳐야 할 {n_bad}건 중)")
    ax.set_title(title)
    ax.legend(frameon=False, fontsize=8, loc="upper left")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def fig_shiftleft(recall: float, p: LossParams, path: Path) -> None:
    plt = _plt()
    fig, ax = plt.subplots(figsize=(7, 3.6))
    ads = [i / 10 for i in range(0, 11)]
    for fix, col in ((0.6, GRAY), (0.8, BLUE), (1.0, "#0f4a96")):
        ys = [precheck(ASSUMED_BASE_CORRECTIONS, a, recall, fix, p)["lead_time"] for a in ads]
        ax.plot(ads, ys, color=col, lw=2)
        ax.text(1.02, ys[-1], f"수정률 {fix:.0%}", fontsize=8, va="center", color=INK)
    ax.set_xlim(0, 1.18)
    ax.set_ylim(0, None)
    ax.set_xlabel("사전 점검 사용률 (가정)")
    ax.set_ylabel("평균 리드타임 (일)")
    ax.set_title(f"사전 점검 사용률과 리드타임 (시뮬레이션, 검출률 {recall:.0%}는 측정값)")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


# ── 보고서 ───────────────────────────────────────────────────────────
def _won(x: float) -> str:
    return f"{x:,.0f}원"


def _row_text(r: Row) -> str:
    extra = f", 건당 ${r.cost_usd:.5f}, 평균 {r.latency_s:.1f}초" if r.cost_usd else ""
    return (f"- {r.name}: 판정 정확도 {r.accuracy:.1%}, 잘못된 승인 {r.false_approvals}건, 잘못된 정정요청 "
            f"{r.false_corrections}건, 담당자확인 {r.escalated}건, 과지급 {_won(r.overpaid)}, "
            f"담당자확인을 사람이 처리한 뒤 정확도 {r.accuracy_hitl:.1%}{extra}")


def main() -> None:
    p = LossParams.load()
    ts, ft = load_testset(), build_freetext_set()
    src = {
        "all": {"규칙만": latest("rules_all_*_claims.csv"),
                "B 에이전트": latest("agent_*_blind_all_*_claims.csv") or latest("agent_*_all_*_claims.csv"),
                "C 에이전트+검증자": latest("verifier_t0.7_*_blind_all_*_claims.csv") or latest("verifier_t0.7_*_all_*_claims.csv")},
        "freetext": {"규칙만": latest("rules_freetext_*_claims.csv"),
                     "B 에이전트 (개선 전)": latest("agent_gpt-4o-mini_freetext_*_claims.csv"),
                     "C 에이전트+검증자 (개선 전)": latest("verifier_t0.7_gpt-4o-mini_freetext_*_claims.csv"),
                     "B 에이전트 (칸 가림 분류)": latest("agent_*_blind_freetext_*_claims.csv"),
                     "C 에이전트+검증자 (칸 가림 분류)": latest("verifier_t0.7_*_blind_freetext_*_claims.csv")},
    }
    rows = {k: [loss_row(n, read_outcomes(f), p, stats=run_stats(f)) for n, f in v.items() if f] for k, v in src.items()}
    c_all = read_outcomes(src["all"]["C 에이전트+검증자"])
    c_ft = read_outcomes(src["freetext"]["C 에이전트+검증자 (칸 가림 분류)"] or src["freetext"]["C 에이전트+검증자 (개선 전)"])
    rc_all, rc_ft = rows["all"][-1], rows["freetext"][-1]

    ks = [0.25, 0.5, 1.0, 1.5, 2.0]
    h_all = [simulate_human(ts, p, k) for k in ks]
    h_ft = [simulate_human(ft, p, k, hidden=True) for k in ks]
    h1, hf1 = h_all[2], h_ft[2]
    n_bad_all = sum(g.verdict == "정정요청" for g in ts.gold_claims.values())
    n_bad_ft = sum(g.verdict == "정정요청" for g in ft.gold_claims.values())
    fig_human(h_all, rc_all.false_approvals, n_bad_all, REPORTS / "m6_human_sim_100.png",
              "사람 단독과 에이전트의 잘못된 승인 (100건 세트, 사람 쪽은 가상 시나리오)")
    fig_human(h_ft, rc_ft.false_approvals, n_bad_ft, REPORTS / "m6_human_sim_freetext.png",
              "사람 단독과 에이전트의 잘못된 승인 (자유 서술 25건, 사람 쪽은 가상 시나리오)")

    recall = detection_recall(c_all + c_ft)
    a, f = ASSUMED_PRECHECK["adoption"], ASSUMED_PRECHECK["fix_rate"]
    base = precheck(ASSUMED_BASE_CORRECTIONS, 0, recall, f, p)
    pre = precheck(ASSUMED_BASE_CORRECTIONS, a, recall, f, p)
    fig_shiftleft(recall, p, REPORTS / "m6_shiftleft.png")
    pareto = fig_pareto(ts, REPORTS / "m6_pareto.png")
    # p-chart: 건별 정정 발생 여부. 개선 전 발생률은 테스트셋의 정정요청 비율(설계값)을 쓴다.
    p_before = n_bad_all / len(ts.claims)
    p_after = p_before * (1 - a * recall * f)
    pc = fig_pchart(p_before, p_after, REPORTS / "m6_pchart.png")

    dec = Path(str(src["all"]["C 에이전트+검증자"]).replace("_claims.csv", "_decisions.jsonl"))
    sw = sweep(dec, {}) if dec.exists() else []

    human_min = p.baseline_review_min + ASSUMED_BASE_CORRECTIONS * p.staff_correction_min
    agent_min = p.agent_assisted_review_min + ASSUMED_BASE_CORRECTIONS * p.staff_correction_min
    L: list[str] = []
    A = L.append
    A("# M6 평가 요약: 정산 서비스 품질 지표가 얼마나 좋아지는가")
    A("")
    A("이 문서의 숫자는 두 종류입니다. '측정'은 합성 테스트셋을 실제로 돌려 얻은 값이고, '가정' 또는 '시뮬레이션'은 "
      "config/loss.yaml 과 eval/m6.py 의 가정값으로 계산한 기대 효과입니다. 두 가지를 섞어 쓰지 않습니다. "
      "테스트셋의 결함 분포는 설계한 것이므로 어떤 결함이 많은지에 대한 근거로 쓰지 않습니다.")
    A("")
    A("## 품질 지표")
    A("")
    A("학생이 느끼는 품질(빠르게)은 두 가지로 잽니다. 정정 횟수는 한 건이 환급 확정까지 되돌아간 횟수이고, "
      "리드타임은 제출부터 환급액 확정까지 걸린 일수입니다. 1차 통과율은 정정 없이 끝난 건의 비율입니다.")
    A("")
    A("검토의 품질(정확하게)은 두 가지 오류로 잽니다. 잘못된 승인은 고쳐야 할 신청을 승인한 것으로 과지급으로 이어지는 "
      "2종 오류(소비자 위험)이고, 잘못된 정정요청은 문제없는 신청을 되돌려 보낸 1종 오류(생산자 위험)입니다. "
      "금액 품질은 과지급액으로 잽니다.")
    A("")
    A("담당자 부담은 건당 담당자 시간(검토 + 정정 처리 + 환수 처리, 분)으로 잽니다.")
    A("")
    A("## 측정: 검토 품질 (합성 100건)")
    A("")
    for r in rows["all"]:
        A(_row_text(r))
    A("")
    A("규칙만으로 100%가 나오는 것은 이 세트의 정답을 같은 규칙으로 만들었기 때문입니다. 이 세트는 계산과 결함 우선순위가 "
      "맞는지 확인하는 용도이고, 에이전트가 필요한 이유는 아래 자유 서술 세트에서 드러납니다.")
    A("")
    A("## 측정: 검토 품질 (자유 서술 25건)")
    A("")
    A("학생이 칸을 잘못 고르거나 영어·상품명으로 적어 규칙(칸 이름과 키워드)이 읽지 못하는 신청입니다.")
    A("")
    for r in rows["freetext"]:
        A(_row_text(r))
    A("")
    reps = [loss_row("", read_outcomes(f), p) for f in sorted(REPORTS.glob("verifier_t0.7_*_blind_freetext_*_claims.csv"))[-3:]]
    A(f"C 조건(칸 가림 분류)은 같은 설정으로 {len(reps)}회 반복했습니다: 판정 정확도 "
      + ", ".join(f"{r.accuracy:.0%}" for r in reps) + ", 잘못된 승인 " + ", ".join(f"{r.false_approvals}건" for r in reps)
      + ", 잘못된 정정요청 " + ", ".join(f"{r.false_corrections}건" for r in reps)
      + ", 담당자확인 " + ", ".join(f"{r.escalated}건" for r in reps)
      + ". 위 줄은 마지막 실행입니다. LLM 판정은 실행마다 조금씩 달라지므로 한 번의 숫자가 아니라 범위로 봅니다.")
    A("")
    A("개선 전 실패의 원인은 칸 이름 앵커링이었습니다. 판정 에이전트가 '기타' 칸의 항공권을 기타로, '보험료' 칸의 로밍 요금제를 "
      "보험료로 분류했고, 검증자도 칸 이름을 믿는 규칙 분류를 기준으로 삼아 통과시켰습니다. 그래서 칸 이름을 가리고 내역 문장만 "
      "보여 주는 분류 단계(tools/blind_classify.py)를 따로 두었습니다. 검사자에게 편향을 주는 정보를 가리는 블라인드 검사와 같은 "
      "원리입니다. 이 분류는 두 세트 592줄 중 589줄이 정답 분류와 같았고, 틀린 3줄은 모두 환불 줄이었습니다. 판정 에이전트에게 "
      "이 결과를 보여 주고, 검증자는 판정의 분류가 이것과 어긋나면 재판정시킵니다(환불 줄은 규칙 기준). "
      "정산 규칙과 결함 코드는 바꾸지 않았습니다.")
    A("")
    rep_files = sorted(REPORTS.glob("verifier_t0.7_*_blind_freetext_*_claims.csv"))[-3:]
    preds = [{o.claim_id: o for o in read_outcomes(f)} for f in rep_files]
    ids = list(preds[0])
    same = sum(len({pr[i].pred for pr in preds}) == 1 for i in ids)
    all_ok = sum(all(pr[i].pred == pr[i].gold for pr in preds) for i in ids)
    varied = [i for i in ids if len({pr[i].pred for pr in preds}) > 1]
    A(f"측정시스템분석(계수형 일치도)으로 보면, {len(preds)}회 반복에서 25건 중 {same}건({same / len(ids):.0%})이 매번 같은 판정을 "
      f"받았고(반복성), {all_ok}건({all_ok / len(ids):.0%})은 매번 정답과 같았습니다(기준 일치). 판정이 갈린 신청은 "
      + (", ".join(f"{i}({'/'.join(pr[i].pred for pr in preds)}, 정답 {preds[0][i].gold})" for i in varied) or "없습니다") + ".")
    A("")
    A("남은 잘못된 승인 1건은 매번 같은 신청(FT-18, 참가비 칸의 '학회 갈라 디너 티켓')입니다. 칸 가림 분류도 이 내역을 참가비로 "
      "볼 때가 있어 두 검사가 같은 방향으로 틀립니다. 만찬 티켓을 참가비로 볼지 식비로 볼지는 사람에게도 애매한 경우여서, "
      "프롬프트를 더 맞추지 않고 담당자께 여쭐 항목으로 남겼습니다. 담당자확인으로 넘어간 1~2건은 재판정 두 번 안에 "
      "분류가 정리되지 않은 신청입니다.")
    A("")
    A("한계도 있습니다. 25건은 작은 세트이고 정답 분류는 설계자가 붙였습니다. 분류 지침에 넣은 일반 범주(통신·로밍, 보관, 관광 등)가 "
      "세트의 유형과 겹쳐 점수에 유리했을 수 있습니다. 새로 만든 내역이나 실제 서류에서 다시 재야 합니다.")
    A("")
    A("## 가정: 담당자 시간")
    A("")
    A(f"담당자가 처음부터 검토하면 건당 {p.baseline_review_min:.0f}분(인터뷰), 에이전트 초안을 확인만 하면 "
      f"{p.agent_assisted_review_min:.0f}분(가정, 미측정), 정정 1회 처리 {p.staff_correction_min:.0f}분(가정), "
      f"잘못된 승인의 사후 환수 {p.recovery_min:.0f}분(가정)으로 계산했습니다.")
    A("")
    A(f"- 정정이 건당 {ASSUMED_BASE_CORRECTIONS}회(인터뷰 1~2회의 가운데)일 때 사람 단독은 건당 {human_min:.1f}분, "
      f"에이전트 초안을 쓰면 {agent_min:.1f}분으로 {1 - agent_min / human_min:.0%} 줄어듭니다.")
    A(f"- 초안 확인 시간이 10분이 아니라 20분이어도 "
      f"{1 - (20 + ASSUMED_BASE_CORRECTIONS * p.staff_correction_min) / human_min:.0%} 줄어듭니다. "
      "이 값은 담당자 섀도 런에서 실제로 재야 하는 가장 중요한 가정입니다.")
    A(f"- 테스트셋 100건 기준으로는 C 조건 건당 {rc_all.staff_min_per_claim:.1f}분(담당자확인 건은 30분으로 계산)입니다.")
    A("")
    A("## 시뮬레이션: 사람 단독 검토와 비교")
    A("")
    A("사람 검토의 오류율은 측정한 적이 없으므로 가상 시나리오입니다. 결함 한 줄을 놓칠 확률을 미포함 항목 3%, "
      "증빙 누락 2%, 금액·환율 10%, 중복 10%, 개인 일정 숙박 15%, 지원 칸에 숨은 미지원 내역 30%로 두었습니다. "
      "인터뷰에서 어렵다고 한 순서만 반영한 값입니다. 정상 줄을 결함으로 잘못 보는 경우는 0으로 두어 사람에게 유리하게 잡았습니다. "
      "신청건의 결함을 모두 놓치면 잘못된 승인으로 세고, 2,000회 반복했습니다.")
    A("")
    A(f"- 100건 세트(고쳐야 할 신청 {n_bad_all}건): 사람 단독은 잘못된 승인 평균 {h1.false_approvals:.1f}건"
      f"(95% 구간 상한 {h1.fa_p95:.0f}건), 과지급 평균 {_won(h1.overpaid)}. 에이전트+검증자는 측정값 "
      f"{rc_all.false_approvals}건, {_won(rc_all.overpaid)}.")
    A(f"- 자유 서술 25건(고쳐야 할 신청 {n_bad_ft}건): 사람 단독은 잘못된 승인 평균 {hf1.false_approvals:.1f}건, "
      f"과지급 평균 {_won(hf1.overpaid)}. 에이전트+검증자는 측정값 {rc_ft.false_approvals}건, {_won(rc_ft.overpaid)}.")
    A("- 누락률을 기본 가정의 0.25배로 낮춰도 사람 단독의 잘못된 승인은 100건 세트에서 평균 "
      f"{h_all[0].false_approvals:.1f}건, 2배면 {h_all[-1].false_approvals:.1f}건입니다(그림 m6_human_sim_100.png).")
    A("")
    A("해석: 에이전트가 사람보다 정확하다는 주장이 아닙니다. 환율·박수·중복처럼 사람이 반복하다 놓치기 쉬운 계산을 코드가 맡으면 "
      "그 부분의 누락이 0이 되고, 사람은 분류와 예외 판단에 시간을 쓸 수 있다는 것입니다. 사람의 실제 누락률은 담당자 논의와 "
      "섀도 런으로 확인해야 합니다.")
    A("")
    A("## 시뮬레이션: 제출 전 사전 점검 (shift-left)")
    A("")
    A("정정 횟수와 리드타임은 검토 단계의 초안만으로는 줄지 않습니다. 결함이 있는 서류는 누가 검토해도 한 번은 되돌아가기 때문입니다. "
      "이 두 지표는 학생이 제출 전에 같은 점검을 받아 미리 고칠 때 줄어듭니다.")
    A("")
    A(f"줄어든 정정 횟수 = 기존 횟수 × (1 − 사용률 × 검출률 × 수정률)로 계산했습니다. 검출률 {recall:.1%}는 측정값"
      f"(두 세트에서 고쳐야 할 신청 {sum(o.gold == '정정요청' for o in c_all + c_ft)}건 중 에이전트가 승인하지 않은 비율)이고, "
      f"사용률 {a:.0%}와 수정률 {f:.0%}는 가정입니다. 리드타임은 첫 검토 대기 {p.queue_days:.0f}일, 학생 재제출 "
      f"{p.student_reply_days:.0f}일, 재검토 {p.staff_recheck_days:.0f}일(모두 가정)로 계산했습니다.")
    A("")
    A(f"- 정정 횟수: 건당 {base['corrections']:.2f}회 → {pre['corrections']:.2f}회 "
      f"({1 - pre['corrections'] / base['corrections']:.0%} 감소)")
    A(f"- 리드타임: 평균 {base['lead_time']:.1f}일 → {pre['lead_time']:.1f}일 "
      f"({1 - pre['lead_time'] / base['lead_time']:.0%} 감소)")
    A(f"- 건당 담당자 시간: 사람 단독 {base['staff_min_human']:.1f}분 → 사전 점검 + 초안 확인 {pre['staff_min_agent']:.1f}분 "
      f"({1 - pre['staff_min_agent'] / base['staff_min_human']:.0%} 감소)")
    lo = precheck(ASSUMED_BASE_CORRECTIONS, 0.3, recall, 0.6, p)
    A(f"- 보수적으로 사용률 30%, 수정률 60%면 정정 {lo['corrections']:.2f}회, 리드타임 {lo['lead_time']:.1f}일입니다"
      "(그림 m6_shiftleft.png).")
    A("")
    from eval.precheck import render as pre_render, run_all as pre_run

    A("## 측정: 사전 점검의 상한 (지적을 모두 고쳤을 때)")
    A("")
    A("위 시뮬레이션의 사용률과 수정률은 가정입니다. 그 상한을 코드로 쟀습니다(eval/precheck.py). 에이전트가 실제로 낸 지적"
      "(C 조건 판정)을 학생이 제출 전에 모두 따랐다고 보고, 고친 신청을 정답 기준으로 다시 판정했습니다. 미지원 항목과 중복 줄은 빼고, "
      "숙박과 환율 금액은 계산값으로 고치고, 빠진 증빙과 사유서는 첨부한다고 보았습니다. 규칙 미정(D6)은 학생이 고칠 수 없어 남습니다.")
    A("")
    for line in pre_render(pre_run()):
        A(line)
    A("")
    A("100건에서 고친 뒤에도 정정요청으로 남는 3건은 모두 300만 원 한도 초과입니다. 학생이 고칠 결함이라기보다 한도까지만 "
      "인정하면 되는 건이어서, 정정으로 되돌릴지 한도로 잘라 승인할지는 담당자께 여쭐 항목입니다. 이 값은 사용률 100%, "
      "수정률 100%일 때의 상한이며, 실제 효과는 이 상한에 사용률과 수정률을 곱한 만큼입니다.")
    A("")
    A("## 관리: 파레토와 p-chart")
    A("")
    A("파레토(m6_pareto.png)는 테스트셋의 결함 줄 수입니다: " + ", ".join(f"{k} {v}건" for k, v in pareto) +
      ". 이 분포는 우리가 설계한 것이므로 실제 순위가 아닙니다. 운영에서는 에이전트가 붙인 결함 코드가 자동으로 쌓이므로 "
      "같은 그림을 실제 데이터로 그려 양식과 안내를 고치는 근거로 쓸 수 있습니다. 실제 정정 사유 비율은 담당자께 여쭐 항목입니다.")
    A("")
    A(f"p-chart(m6_pchart.png)는 주당 {ASSUMED_WEEKLY_N}건을 가정한 시뮬레이션입니다. 개선 전 12주의 정정 발생률로 관리 한계를 "
      f"정했고(중심선 {pc['pbar']:.2f}, UCL {pc['ucl']:.2f}, LCL {pc['lcl']:.2f}), 사전 점검 도입 후 12주 평균은 "
      f"{pc['after_mean']:.2f}, 그중 {pc['below_lcl']}주가 하한 아래에 찍혔습니다. 개선이 우연 변동이 아니라 공정 수준의 이동으로 "
      "보인다는 뜻이며, 운영에서는 한계를 다시 계산해 새 수준을 유지하는지 관리합니다.")
    A("")
    if sw:
        A("## 검증자 임계값 (측정값의 오프라인 재계산)")
        A("")
        A("100건 C 조건의 첫 판정에 대해 저장된 검증 점수로, 임계값을 바꾸면 몇 건이 그대로 통과하고 몇 건이 재판정으로 가는지 "
          "다시 계산했습니다. 재판정 이후의 결과는 다시 돌리지 않았습니다.")
        A("")
        for t in (0.5, 0.6, 0.7, 0.8, 0.9):
            s1 = next(x for x in sw if x["t"] == t and x["rule"] == "점수만")
            s2 = next(x for x in sw if x["t"] == t and x["rule"] == "점수+코드")
            A(f"- 임계값 {t}: 점수만 보면 재판정 {s1['rejudge']}건, 코드 불일치도 실패로 보면 재판정 {s2['rejudge']}건")
        A("")
        A("임계값을 0.5에서 0.8까지 바꿔도 재판정되는 건수는 달라지지 않습니다. 항목 하나가 틀려도 점수는 0.8~0.9로 남아 "
          "임계값만으로는 걸러지지 않기 때문입니다(이전 실행 verifier_t0.7_* 와 verifier-strictcode_t0.7_* 비교에서도 같았습니다). "
          "그래서 임계값은 0.7로 두고, 코드 검증에서 불일치가 하나라도 있으면 실패로 처리하는 규칙을 함께 씁니다. "
          "임계값보다 코드 불일치 규칙이 실제 합격 기준 역할을 합니다.")
        A("")
    A("## 아직 검증하지 못한 것")
    A("")
    A("- 초안이 있을 때 담당자 검토 시간(10분 가정)과 정정 1회 처리 시간(15분 가정)")
    A("- 학생의 사전 점검 사용률과 수정률, 학생 재제출까지 걸리는 일수")
    A("- 사람 검토의 실제 누락률")
    A("- 실제 서류(사진 영수증, 자유 서술 내역)에서의 분류 정확도. 영수증 사진 읽기는 합성 20장에서만 100%였습니다.")
    A("- 판정과 검증에 같은 모델(gpt-4o-mini)을 쓰는 한계")
    (REPORTS / "summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
