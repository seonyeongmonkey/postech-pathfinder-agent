"""lec02_04_streamlit 패턴의 계산부: 품질 관리 화면이 쓰는 파레토, p-chart, 이상 신호, 개선 제안 (LLM 없음).

판정 기록이 쌓이면 결함이 어디서 생기는지(파레토)와 정정 발생률이 관리 상태인지(p-chart)를 보여 주고,
상위 결함에 대한 프로세스 개선 제안을 함께 낸다. 검사 결과를 공정 개선으로 되돌리는 고리다.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, datetime

DEFECT_NAMES = {"D1": "미지원 항목", "D2": "개인 일정 숙박", "D3": "증빙 누락", "D4": "금액·환율 불일치",
                "D5": "중복·한도", "D6": "규칙 미정"}

# 결함 유형 → 원인과 예방 조치 (재발 방지, 실수 방지 장치). CLAUDE.md 12장 프로세스 개선 분석.
ACTIONS = {
    "D1": ("보고서 양식에 지원하지 않는 식비·현지교통비 칸이 있어 학생이 그대로 적습니다.",
           "양식에서 미지원 칸을 없애거나 '지원 불가'로 표시하고, 계획서 승인 메일에서 미지원 항목을 미리 안내합니다."),
    "D2": ("숙박 인정 기간(학회 전날 밤~마지막 날 밤)을 학생이 제출 전에 알기 어렵습니다.",
           "접수 화면에서 학회 날짜를 넣으면 인정 박수와 비례 금액을 자동으로 보여 줍니다."),
    "D3": ("영수증 파일과 소요비용 표를 따로 내서 빠진 증빙을 제출 전에 알 수 없습니다.",
           "제출 전 사전 점검에서 표의 줄마다 증빙이 있는지 확인하고 빠진 줄을 알려 줍니다."),
    "D4": ("결제일 환율을 학생이 직접 찾아 계산합니다(주말·100엔 단위에서 자주 틀림).",
           "결제일과 외화 금액만 받고 원화는 시스템이 계산해 채웁니다."),
    "D5": ("같은 영수증을 두 줄에 적거나 한도를 넘겨 신청합니다.",
           "접수 화면에서 영수증 번호 중복과 300만 원 한도를 바로 표시합니다."),
    "D6": ("공휴일 결제 환율, 2인 1실 분담처럼 정해진 규칙이 없습니다.",
           "학생지원팀이 기준을 정해 안내문과 규칙 파일에 넣으면 담당자확인 건이 줄어듭니다."),
}


# ── 파레토 ────────────────────────────────────────────────────────────
def pareto(counts: dict[str, int]) -> list[dict]:
    items = sorted(((k, v) for k, v in counts.items() if v), key=lambda x: -x[1])
    total = sum(v for _, v in items)
    out, cum = [], 0
    for k, v in items:
        cum += v
        out.append({"code": k, "name": f"{k} {DEFECT_NAMES.get(k, '')}".strip(), "count": v,
                    "share": v / total, "cum": cum / total})
    return out


def vital_few(rows: list[dict], cutoff: float = 0.8) -> list[dict]:
    """누적 80%에 드는 상위 결함 (중점 관리 대상)."""
    out = []
    for r in rows:
        out.append(r)
        if r["cum"] >= cutoff:
            break
    return out


# ── p-chart ───────────────────────────────────────────────────────────
@dataclass
class PPoint:
    label: str          # 주 이름
    n: int              # 그 주 신청 건수
    defective: int      # 정정이 발생한 건수
    phase: str = "기준"  # 기준 / 이후
    p: float = 0.0
    ucl: float = 0.0
    lcl: float = 0.0
    signal: str = ""    # 이상 신호 설명 (없으면 빈 문자열)


@dataclass
class PChart:
    pbar: float
    points: list[PPoint]
    n_base: int

    @property
    def signals(self) -> list[PPoint]:
        return [p for p in self.points if p.signal]


def p_chart(points: list[PPoint], base_phase: str = "기준", run_len: int = 8) -> PChart:
    """기준 구간으로 중심선을 정하고, 주마다 건수가 달라도 되도록 한계를 점별로 계산한다(3시그마).

    이상 신호: 한계 밖의 점(규칙 1), 중심선 한쪽으로 연속 run_len 점(런 규칙, 공정 수준 이동).
    """
    base = [p for p in points if p.phase == base_phase] or points
    n_sum = sum(p.n for p in base)
    pbar = sum(p.defective for p in base) / n_sum if n_sum else 0.0
    side_run, last_side = 0, 0
    for p in points:
        p.p = p.defective / p.n if p.n else 0.0
        sd = (pbar * (1 - pbar) / p.n) ** 0.5 if p.n else 0.0
        p.ucl, p.lcl = min(1.0, pbar + 3 * sd), max(0.0, pbar - 3 * sd)
        side = (p.p > pbar) - (p.p < pbar)
        side_run = side_run + 1 if (side == last_side and side != 0) else (1 if side != 0 else 0)
        last_side = side
        if p.n and p.p > p.ucl:
            p.signal = "상한 초과: 정정이 평소보다 많습니다. 원인을 확인하십시오."
        elif p.n and p.p < p.lcl:
            p.signal = "하한 미만: 정정이 평소보다 뚜렷이 줄었습니다(개선)."
        elif side_run >= run_len:
            p.signal = f"중심선 {'위' if side > 0 else '아래'}로 {side_run}주 연속: 공정 수준이 이동했습니다."
    return PChart(pbar, points, len(base))


def weekly_points(records: list[tuple[str, bool]]) -> list[PPoint]:
    """(접수 시각 ISO 문자열, 정정 발생 여부) → 주별 점. 화면에서 처리한 실제 기록용."""
    by: dict[tuple[int, int], list[bool]] = {}
    for ts, bad in records:
        try:
            d = datetime.fromisoformat(ts).date()
        except ValueError:
            continue
        y, w, _ = d.isocalendar()
        by.setdefault((y, w), []).append(bad)
    return [PPoint(f"{y}-W{w:02d}", len(v), sum(v)) for (y, w), v in sorted(by.items())]


# ── 운영 시뮬레이션 (화면 데모용. 실제 기록이 쌓이기 전까지) ──────────────────
def simulate_operation(
    claims: list[tuple[str, list[str]]],   # (정답 판정, 결함 코드 목록) : 합성 테스트셋의 신청건
    weeks_before: int = 12, weeks_after: int = 12, n_per_week: int = 20,
    adoption: float = 0.6, detect: float = 0.99, fix: float = 0.8, seed: int = 20261216,
    start: date = date(2027, 3, 1),
) -> tuple[list[PPoint], dict[str, int], dict[str, int]]:
    """주마다 테스트셋에서 신청을 뽑는다. 도입 후에는 사전 점검을 쓴 학생이 지적받은 결함을 제출 전에 고친다.

    반환: 주별 점, 도입 전 결함 수, 도입 후 결함 수. 테스트셋의 결함 분포는 설계한 것이고 사용률·수정률은 가정이다.
    D6(규칙 미정)은 학생이 고칠 수 없으므로 그대로 남는다.
    """
    rng = random.Random(seed)
    pts, before, after = [], {}, {}
    for w in range(weeks_before + weeks_after):
        phase = "기준" if w < weeks_before else "이후"
        n = max(5, n_per_week + rng.randint(-5, 5))
        bad = 0
        for _ in range(n):
            verdict, codes = claims[rng.randrange(len(claims))]
            codes = list(codes)
            if phase == "이후" and codes and rng.random() < adoption:
                codes = [c for c in codes if c == "D6" or not (rng.random() < detect and rng.random() < fix)]
            bad += bool(codes)
            tgt = before if phase == "기준" else after
            for c in codes:
                tgt[c] = tgt.get(c, 0) + 1
        y, wk, _ = date.fromordinal(start.toordinal() + 7 * w).isocalendar()
        pts.append(PPoint(f"{y}-W{wk:02d}", n, bad, phase))
    return pts, before, after
