"""세 번째 계산 방법: 뒤에서 앞으로 계산하는 재귀식(후방 재귀)으로 BEL을 다시 구해 산출모형과 대조한다.

  python verification/recursion_check.py

산출모형(engine)은 '앞에서 뒤로' 유지계약을 굴리며 현금흐름을 더한다.
이 파일은 '만기에서 거꾸로' 한 해씩 가치를 구한다: V_t = (사업비_t - 보험료_t) + v x [ q x S + (1-q)(1-w) x V_(t+1) ]  (V_만기 = 0)
계산 순서와 알고리즘이 달라 한쪽에만 생기는 구현 실수(누적, 할인 시점, 유지계약 수 처리)를 잡는다.
같은 규칙서를 따르므로 규칙 자체의 오류는 잡지 못한다. 대상: 기준 + 4단계 시나리오 8개, 가상 계약 10,000건.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import bulk_validation as B
import step4_sensitivity as S

TOL = 0.01


def rec_bel(r, qm, qf, I=B.I, W=B.W, qmult=1.0, bm=1.0, am=1.0):
    tab = qm if r["sex"] == "M" else qf
    n = int(r["term"]); v = 1 / (1 + I)
    V = 0.0                                   # 만기 시점의 잔여 의무
    for t in range(n - 1, -1, -1):
        q = min(tab[int(r["age"]) + t] * qmult, 1.0)
        paying = t < r["pay_term"]
        exp = (B.BETA * bm * r["premium"] if paying else 0.0) + (B.ALPHA * am * r["premium"] if t == 0 else 0.0)
        prem = r["premium"] if paying else 0.0
        V = (exp - prem) + v * (q * r["sum_assured"] + (1 - q) * (1 - (W[t] if hasattr(W, "__len__") else W)) * V)
    return V


def main():
    lt = B.load_lt()
    df, _ = B.generate(S.N, S.SEED, lt)
    qm, qf = lt["q_m"].tolist(), lt["q_f"].tolist()
    recs = df.to_dict("records")
    ok = True
    for name, mut, ind in [("기준", {}, {})] + [(s[0], s[1], s[2]) for s in S.SCEN]:
        _, bel = B.engine(df, lt, mut=mut)
        ref = np.array([rec_bel(r, qm, qf, **ind) for r in recs])
        d = np.abs(bel.values - ref).max()
        ok &= d <= TOL
        print(f"{name:12s} 최대 차이 {d:.2e}원")
    print("후방 재귀 대조 판정:", "일치" if ok else "불일치")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
