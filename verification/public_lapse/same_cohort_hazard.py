"""같은 가입 집단을 추적해 경과연도별 해지율(이탈률)을 만든다.

  python verification/public_lapse/same_cohort_hazard.py

공시표는 올해(2026-06)와 전년 동기(2025-06) 값을 함께 싣는다. 2025-06의 k회차와 2026-06의 (k+12)회차는 같은 가입 집단이므로
  (k+1)년차 해지율 = 1 - 유지율(2026-06, k+12회차) / 유지율(2025-06, k회차)
1년차는 1 - 유지율(2026-06, 13회차). 음수(집단 구성이 달라 비율이 1을 넘음)는 제외하고 개수를 기록한다.
이 값은 해지만이 아니라 효력상실·사망 등 모든 이탈을 포함하며, 금액(보험료) 기준·회사 전체 상품 평균이다.
"""
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent


def hazards(d=None):
    d = pd.read_csv(HERE / "input_klia_persistency_2026Q2.csv", encoding="utf-8-sig") if d is None else d
    d = d[d["회차"] > 0]
    p, q = d.pivot(index="회사", columns="회차", values="2026-06"), d.pivot(index="회사", columns="회차", values="2025-06")
    out = {1: 1 - p[13] / 100}
    for k in (25, 37, 49, 61, 73, 85):
        if k in p.columns and k - 12 in q.columns:
            out[(k - 1) // 12] = 1 - p[k] / q[k - 12]            # 25회차 -> 2년차, 37 -> 3년차, ...
    return out


def summary():
    rows = []
    for yr, s in sorted(hazards().items()):
        s = s.dropna(); ok = s[(s >= 0) & (s < 1)]
        rows.append({"경과연도": yr, "회사수": len(s), "제외(음수)": int((s < 0).sum()), "유효": len(ok), "평균": ok.mean(), "중앙값": ok.median(),
                     "25분위": ok.quantile(.25), "75분위": ok.quantile(.75), "최소": ok.min(), "최대": ok.max()})
    return pd.DataFrame(rows)


if __name__ == "__main__":
    r = summary()
    r.to_csv(HERE / "same_cohort_hazard_2026Q2.csv", index=False, encoding="utf-8-sig")
    print(r.round(4).to_string(index=False))
    d = pd.read_csv(HERE / "input_klia_persistency_2026Q2.csv", encoding="utf-8-sig"); h = d[d["회차"] == 0]
    print(f"효력상실 및 해약률(반기 누적, 금액 기준): 중앙값 {h['2026-06'].median():.2f}% (n={len(h)}), 연 환산 약 {2*h['2026-06'].median():.1f}% — 모든 경과연도·상품 합산")
    p = d[d["회차"] > 0].pivot(index="회사", columns="회차", values="2026-06")
    x = (1 - p[25] / p[13]).dropna()
    print(f"참고: 같은 날짜 25회차/13회차(집단이 다름) 방식의 2년차 중앙값 {x.median():.4f} (n={len(x)}), 음수 {int((x<0).sum())}개사")
