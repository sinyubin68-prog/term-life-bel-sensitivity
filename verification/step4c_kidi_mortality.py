"""4단계 보강 3: 보험개발원 제9회 경험생명표(보험가입자 사망률)로 사망률을 바꾸면 BEL이 얼마나 달라지는지 본다.

자료: public_mortality/input_kidi_exp_life_table_9th.csv  (보험개발원 '참조순보험요율예시' 페이지에 5세 간격으로 공개된 값 그대로).
* 5세 간격만 공개되므로 사이 연령은 사망률의 로그를 선형 보간, 20세 미만/80세 초과는 가장 가까운 공개 연령의 '경험/국민 비율'을 유지한다.
  (가상 계약의 도달 연령은 20~79세라 대부분 공개 구간 안이다.)
* 이 표는 '사망'만의 보험가입자 통계다. 무해지 정기보험 전용 경험통계가 아니고, 회사별 선택효과·보험종류 차이는 반영되지 않는다.
* 보험료를 고정하면 BEL이 크게 음수가 된다 -> 사망률을 바꾸면 균형 보험료(BEL=0이 되는 보험료)가 어떻게 달라지는지도 대표 계약으로 함께 본다.
검증: 순수 파이썬 반복문, 후방 재귀식 두 가지로 재계산. 비율 1.0(국민 표 그대로) 대조에서 기준과 일치해야 한다.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import bulk_validation as B
import step4_sensitivity as S
import step4b_public_data as P

TOL = 0.01
SRC = Path(__file__).parent / "public_mortality" / "input_kidi_exp_life_table_9th.csv"


def exp_table(lt, mult=1.0):
    d = pd.read_csv(SRC, encoding="utf-8-sig")
    out = lt.copy()
    ages = lt["age"].to_numpy(float)
    for col, key in (("q_m", "남자"), ("q_f", "여자")):
        a, v = d["연령"].to_numpy(float), d[key].to_numpy(float)
        qk = lt[col].to_numpy(float)
        inside = np.exp(np.interp(ages, a, np.log(v)))               # 로그 선형 보간(공개 구간)
        ratio_edge = np.where(ages < a[0], v[0] / qk[int(a[0])], v[-1] / qk[int(a[-1])])
        out[col] = np.where((ages >= a[0]) & (ages <= a[-1]), inside, qk * ratio_edge) * mult
    return out


def main():
    if B.BASELINE == "v3":
        print("step4c는 전 국민 표 기준선(v1·v2)과의 비교용이다. v3는 이미 경험생명표라 건너뜀."); sys.exit(0)
    lt = B.load_lt()
    df, _ = B.generate(S.N, S.SEED, lt)
    recs = df.to_dict("records")
    z0 = np.full(B.MAXT + 1, B.I)
    W = np.array(B.W, float)
    _, base = B.engine(df, lt)
    rows, ok = [], True
    for name, mult in (("경험생명표 그대로", 1.0), ("경험생명표 x1.2 (스트레스)", 1.2), ("경험생명표 x0.8", 0.8)):
        lt2 = exp_table(lt, mult)
        _, bel = B.engine(df, lt2)
        qm, qf = lt2["q_m"].tolist(), lt2["q_f"].tolist()
        a = np.array([P.ind_bel_c(r, qm, qf, z0, W) for r in recs])
        b = np.array([P.rec_bel_c(r, qm, qf, z0, W) for r in recs])
        d1, d2 = np.abs(bel.values - a).max(), np.abs(bel.values - b).max()
        ok &= max(d1, d2) <= TOL
        dl = bel - base
        ratio_all = float(np.mean(lt2["q_m"][20:80].values / lt["q_m"][20:80].values))
        rows.append({"시나리오": name, "BEL 합계 변화(원)": dl.sum(), "계약당 평균(원)": dl.mean(), "감소 계약 비율": float((dl < 0).mean()),
                     "반복문 최대차이(원)": d1, "후방 재귀 최대차이(원)": d2})
    # 대표 계약: 균형 보험료
    rep = {"sex": "M", "age": 40, "term": 20, "pay_term": 20, "sum_assured": 100_000_000}
    def eq_prem(l):
        qm, qf = l["q_m"].tolist(), l["q_f"].tolist()
        c = P.ind_bel_c({**rep, "premium": 0.0}, qm, qf, z0, W)
        k = P.ind_bel_c({**rep, "premium": 1.0}, qm, qf, z0, W) - c
        return -c / k
    p_base, p_exp = eq_prem(lt), eq_prem(exp_table(lt))
    res = pd.DataFrame(rows)
    S.OUT.mkdir(exist_ok=True)
    res.to_csv(S.OUT / "kidi_mortality_scenarios.csv", index=False, encoding="utf-8-sig")
    print(f"[사망률] 보험개발원 제9회 경험생명표(5세 간격 공개값, 로그 선형 보간) / 기준선 {B.BASELINE}")
    d = pd.read_csv(SRC, encoding="utf-8-sig")
    print("   경험/국민 사망률 비율(남자): " + ", ".join(f"{int(a)}세 {v/lt['q_m'][int(a)]:.2f}" for a, v in zip(d['연령'], d['남자']) if a in (20, 30, 40, 50, 60, 70, 80)))
    print("   경험/국민 사망률 비율(여자): " + ", ".join(f"{int(a)}세 {v/lt['q_f'][int(a)]:.2f}" for a, v in zip(d['연령'], d['여자']) if a in (20, 30, 40, 50, 60, 70, 80)))
    print(res.to_string(index=False, float_format=lambda x: f"{x:,.4f}"))
    print(f"   대표 계약(남 40세 20년납 20년 1억) 균형 보험료: 국민 표 {p_base:,.0f}원 -> 경험생명표 {p_exp:,.0f}원 ({p_exp/p_base-1:+.1%})")
    # 비율 1.0 항등 대조
    same = lt.copy()
    _, b2 = B.engine(df, same)
    ok &= float(np.abs(b2.values - base.values).max()) == 0
    print("   별도 구현 두 가지와 대조:", "일치" if ok else "불일치")
    print("4단계 보강3 판정:", "통과" if ok else "실패")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
