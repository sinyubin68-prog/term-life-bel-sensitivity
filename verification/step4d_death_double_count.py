"""4단계 보강 4: 사망 이중계상 크기 재측정(기준선별). 공시 이탈률에는 사망이 포함돼 있는데 모형은 사망률을 따로 반영한다.

해지율 W(경과연도별)에서 가상 계약의 경과연도별 평균 사망률 qbar(해당 기준선의 생명표)를 뺀 W' = max(W - qbar, 0)로 바꿔 BEL 합계 변화를 본다(보험료 고정).
이것은 '이탈률 중 사망 몫'을 평균 사망률로 근사한 것이다. 계약별 연령·성별 차이, 효력상실과 사망의 겹침, 사망 이탈이 이미 경험 사망률 수준과 같다는 가정은 확인하지 못했다.
검증: 반복문·후방 재귀 재계산과 엔진 일치.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import bulk_validation as B
import step4_sensitivity as S
import step4b_public_data as P


def main():
    lt = B.load_lt()
    df, _ = B.generate(S.N, S.SEED, lt)
    recs = df.to_dict("records"); qm, qf = lt["q_m"].tolist(), lt["q_f"].tolist()
    z = np.full(B.MAXT + 1, B.I)
    QB = P.qbar(df, lt)
    W0 = np.array(B.W, float)
    W1 = np.maximum(W0 - QB, 0)
    _, base = B.engine(df, lt)
    _, bel = B.engine(df, lt, mut={"W": W1})
    a = np.array([P.ind_bel_c(r, qm, qf, z, W1) for r in recs]); b = np.array([P.rec_bel_c(r, qm, qf, z, W1) for r in recs])
    d1, d2 = np.abs(bel.values - a).max(), np.abs(bel.values - b).max()
    ok = max(d1, d2) <= 0.01
    dl = (bel - base)
    # 비교용: 해지율 전체를 ±로 움직인 효과(같은 기준선)
    _, hi = B.engine(df, lt, mut={"W": W0 * 1.6}); _, lo = B.engine(df, lt, mut={"W": W0 * 0.6})
    print(f"[사망 이중계상] 기준선 {B.BASELINE}, 가상 계약 {len(df):,}건, 보험료 고정")
    print("   경과연도 1~7 해지율 W(%): " + ", ".join(f"{x*100:.1f}" for x in W0[:7]))
    print("   경과연도 1~7 평균 사망률(%): " + ", ".join(f"{x*100:.2f}" for x in QB[:7]) + "  / 15~20년차 " + ", ".join(f"{x*100:.2f}" for x in QB[14:20:5]))
    print("   사망 몫 제외 해지율 W'(%): " + ", ".join(f"{x*100:.1f}" for x in W1[:7]))
    print(f"   BEL 합계 변화: {dl.sum()/1e8:+.2f}억원 (해지율 x1.6은 {(hi-base).sum()/1e8:+.2f}억, x0.6은 {(lo-base).sum()/1e8:+.2f}억)")
    print(f"   엔진 대조 최대차이: 반복문 {d1:.2e}원, 후방 재귀 {d2:.2e}원 -> {'일치' if ok else '불일치'}")
    S.OUT.mkdir(exist_ok=True)
    # 사망 몫을 평균 사망률의 몇 배로 가정해도 되는지 모르므로 범위로 본다(상한: 계약 중 경과연도별 최대 사망률)
    tt = np.arange(B.MAXT)[None, :]
    idx = np.clip(df["age"].values[:, None] + tt, 0, len(lt) - 1)
    qq = np.where(df["sex"].to_numpy(dtype=object)[:, None] == "M", lt["q_m"].values[idx], lt["q_f"].values[idx])
    QMAX = qq.max(0)
    print("   사망 몫 가정별 BEL 합계 변화(억원):")
    rng = []
    for name, sub in [("평균 사망률 x1", QB), ("x2", 2 * QB), ("x5", 5 * QB), ("x10", 10 * QB), ("계약 중 최대 사망률", QMAX)]:
        Wr = np.maximum(W0 - sub, 0)
        _, br = B.engine(df, lt, mut={"W": Wr})
        ar = np.array([P.ind_bel_c(r, qm, qf, z, Wr) for r in recs])
        ok &= float(np.abs(br.values - ar).max()) <= 0.01
        v = (br - base).sum()
        rng.append((name, v))
        print(f"      {name}: {v/1e8:+.2f}")
    pd_ = __import__("pandas")
    pd_.DataFrame(rng, columns=["사망 몫 가정", "BEL 합계 변화(원)"]).to_csv(S.OUT / "death_double_count_range.csv", index=False, encoding="utf-8-sig")
    import pandas as pd
    pd.DataFrame({"경과연도": np.arange(B.MAXT), "해지율W": W0, "평균사망률": QB, "W_사망제외": W1}).to_csv(S.OUT / "death_double_count.csv", index=False, encoding="utf-8-sig")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
