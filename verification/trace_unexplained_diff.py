"""미설명 차이 4.4억원 사건의 '좁혀 가기' 재현 (v1 기준).

중요: 처음 구현의 오류 코드는 저장소에 남아 있지 않다(처음 커밋부터 수정본이다).
그래서 이 스크립트는 '관측 차이에 (실제 지급 - 예상 지급) 보험금을 더한' 오류를 step4_sensitivity.walk 위에 다시 만들어,
그 상태에서 원인을 단계적으로 좁혀 가는 절차를 보여 준다. 처음 그날의 실제 행동 기록이 아니라 같은 증상의 재현이다.

  BEL_BASELINE=v1 python verification/trace_unexplained_diff.py
"""
import sys
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import bulk_validation as B
import step4_sensitivity as S

STEPS = ["연초 수납 반영", "이자 부리", "예상 보험금 지급", "관측 차이", "가정변경 사망률", "가정변경 해지율", "가정변경 할인율"]
lt = B.load_lt()
df, _ = B.generate(S.N, S.SEED, lt)
cf0, base = B.engine(df, lt)
w = S.walk(df, lt, base, cf0)
extra = w["참고: 초과 지급 보험금(BEL 밖)"]

# 재현: 관측 차이에 초과 지급 보험금을 더한 처음 구현의 오류
bug = w.copy()
bug["관측 차이"] = w["관측 차이"] + extra
bug["미설명 차이"] = bug["기말 BEL(직접)"] - (bug["기초 BEL"] + bug[STEPS].sum(axis=1))
u = bug["미설명 차이"]

def line(s=""): print(s)
line("== 0단계: 증상 ==  (허용오차 0.01원/계약)")
line(f"합계 미설명 차이 {u.sum():,.0f}원 ({u.sum()/1e8:.2f}억원), 계약별 최대 {u.abs().max():,.2f}원, 허용오차 초과 {(u.abs()>S.TOL).sum():,}건 / {len(u):,}건")

line("\n== 1단계: 전체에 퍼진 문제인가, 일부 계약 문제인가 ==")
q = u.abs().quantile([0, .5, .9, 1])
line(f"계약별 |차이| 분포: 최소 {q[0]:.2f}, 중앙 {q[.5]:.2f}, 90% {q[.9]:.2f}, 최대 {q[1]:.2f}원")
line(f"차이 0인 계약(허용오차 이내) {(u.abs()<=S.TOL).sum():,}건 -> {'일부 계약에만 발생' if (u.abs()<=S.TOL).any() else '모든 계약에서 발생'}")

line("\n== 2단계: 어떤 계약에서 큰가 (가입 속성과의 상관) ==")
att = df.set_index("source_row_id").reindex(w["source_row_id"])
for c in [c for c in ["age", "sum_assured", "term", "pay_term"] if c in att.columns]:
    r = np.corrcoef(att[c].astype(float).values, u.abs().values)[0, 1]
    line(f"|차이|와 {c} 상관계수 {r:+.2f}")

line("\n== 3단계: 어느 열이 차이와 '금액이 정확히 같은가' (상관계수는 같이 움직이는 열을 다 지목해서 쓰지 않는다) ==")
cand = STEPS + ["참고: 초과 지급 보험금(BEL 밖)"]
rows = [(c, min((u - bug[c]).abs().max(), (u + bug[c]).abs().max())) for c in cand]
for c, d in sorted(rows, key=lambda x: x[1]):
    line(f"  {c:<28s} |차이 -/+ 열| 최대 {d:,.2f}원")
line("  -> 오차 1e-8원대로 일치하는 열만 원인 후보다.")

line("\n== 4단계: 가설 '초과 지급 보험금이 BEL 변동에 들어갔다' 확인 ==")
line(f"미설명 차이 + 초과 지급 보험금 = 계약별 최대 {(u + extra).abs().max():.2e}원 (0이면 차이가 정확히 그 금액)")
line(f"합계: 미설명 {u.sum():,.0f}원, 초과 지급 보험금 {extra.sum():,.0f}원")

line("\n== 5단계: 원인 설명 ==")
line("BEL은 '앞으로 낼 돈의 현가'다. 이미 지급된 보험금(현금)은 BEL이 아니라 손익이다.")
line("그런데 관측 단계에 넣어서, 기말 BEL을 직접 계산한 값과 어긋났다.")

line("\n== 6단계: 수정 후 확인 (같은 지표: 합계) ==")
line(f"수정 전 합계 {u.sum():,.0f}원 -> 수정 후 합계 {w['미설명 차이'].sum():.2e}원, 계약별 최대 {w['미설명 차이'].abs().max():.2e}원")
