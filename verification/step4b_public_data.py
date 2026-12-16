"""4단계 보강: 공개 자료로 할인율(국고채 금리 곡선)과 해지율(FISIS 공시 유지율 분포)을 바꿔 BEL이 얼마나 달라지는지 본다.

  python verification/step4b_public_data.py            (저장된 금리 파일 사용; 없으면 한국은행 ECOS에서 받음)
  python verification/step4b_public_data.py --refresh   (ECOS에서 다시 받음)

* 금리: 한국은행 ECOS 817Y002(시장금리 일별) 국고채 1·2·3·5·10·20·30년 수익률, 기준일 고정. 시험용 공개 키(sample)로 받는다.
  국고채 수익률을 연복리 현물이자율로 보고 선형 보간한 단순 근사다. 감독 기준의 무위험 곡선(유동성 프리미엄, 장기 외삽)이 아니다.
* 해지율: baseline/v1/input_fisis_persistency_life.csv(생보 22개사, 202606 기준)의 13·25회차 유지율에서 1·2년차만 환산한다.
  3년차 이후는 공개 API에 자료가 없고 PDF 환산값은 표본 5개·생보 손보 혼합·음수 포함이라 쓸 수 없다 -> 계속 가정이다.
검증: 순수 파이썬 재계산, 후방 재귀식(현물이자율 버전), 노트북 parts()로 대표 계약 대조.
"""
import json, sys, urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import bulk_validation as B
import step4_sensitivity as S
sys.path.insert(0, str(Path(__file__).parent / "public_lapse"))
import same_cohort_hazard as SC

REF_DATE = "20261214"
TENORS = [(1, "010190000"), (2, "010195000"), (3, "010200000"), (5, "010200001"), (10, "010210000"), (20, "010220000"), (30, "010230000")]
OUTD = S.OUT
KTB_CSV = OUTD / "input_ktb_yield.csv"
TOL = 0.01


def fetch_ktb():
    rows = []
    for yr, code in TENORS:
        url = f"https://ecos.bok.or.kr/api/StatisticSearch/sample/json/kr/1/1/817Y002/D/{REF_DATE}/{REF_DATE}/{code}"
        r = json.load(urllib.request.urlopen(url, timeout=30))["StatisticSearch"]["row"][0]
        rows.append({"만기(년)": yr, "ECOS 항목코드": code, "항목": r["ITEM_NAME1"], "기준일": r["TIME"], "수익률(연%)": float(r["DATA_VALUE"])})
    return pd.DataFrame(rows)


def load_curve(refresh=False):
    OUTD.mkdir(exist_ok=True)
    if refresh or not KTB_CSV.exists():
        fetch_ktb().to_csv(KTB_CSV, index=False, encoding="utf-8-sig")
    k = pd.read_csv(KTB_CSV, encoding="utf-8-sig")
    assert (k["기준일"].astype(str) == REF_DATE).all()
    t = np.arange(B.MAXT + 1)
    z = np.interp(t, k["만기(년)"], k["수익률(연%)"]) / 100.0       # 1년 미만은 1년 값으로 평평하게
    return k, z


def lapse_head():
    d = pd.read_csv(B.BASE / "input_fisis_persistency_life.csv", encoding="utf-8-sig")
    cur = d[d["base_month"] == d["base_month"].max()].dropna().copy()
    r13, r25 = cur["13회차 계약유지율"] / 100, cur["25회차 계약유지율"] / 100
    h1, h2 = 1 - r13, 1 - r25 / r13
    q = lambda p: (float(h1.quantile(p)), float(h2.quantile(p)))
    return {"기준": int(d["base_month"].max()), "회사수": len(cur), "중앙": q(.5), "25분위": q(.25), "75분위": q(.75),
            "최소": (float(h1.min()), float(h2.min())), "최대": (float(h1.max()), float(h2.max()))}


def _hold(vals7, tail=None):
    r = pd.Series(vals7).ffill().values
    return np.array(list(r) + [r[-1] if tail is None else tail] * (B.MAXT - 7))


def cohort_curve(stat, only=None, year=None, tail=None):
    """같은 가입 집단 방식의 1~7년차 곡선(%s). 8년차 이후는 7년차 값(또는 tail)을 유지한다(자료 없음 -> 가정).
    only: 특정 회사만, year: 특정 연도 공시 파일만."""
    if year is not None:
        r = SC.by_vintage()[year].reindex(range(1, 8)).values
    else:
        r = SC.summary(only=only).set_index("경과연도")[stat].reindex(range(1, 8)).values
    return _hold(r, tail)


def qbar(df, lt):
    """가상 계약의 경과연도별 평균 사망률(이탈률에서 사망 몫을 덜어내는 보정용)."""
    t = np.arange(B.MAXT)[None, :]
    idx = np.clip(df["age"].values[:, None] + t, 0, len(lt) - 1)
    q = np.where(df["sex"].to_numpy(dtype=object)[:, None] == "M", lt["q_m"].values[idx], lt["q_f"].values[idx])
    return q.mean(0)


def wvec(head, tail):
    return np.array([head[0], head[1]] + [tail] * (B.MAXT - 2))


def ind_bel_c(r, qm, qf, z, W):
    """순수 파이썬 재계산: 만기별 현물이자율 z[t], 연도별 해지율 W[t]."""
    tab = qm if r["sex"] == "M" else qf
    L, bel = 1.0, 0.0
    for t in range(int(r["term"])):
        q = tab[int(r["age"]) + t]
        paying = t < r["pay_term"]
        prem = L * r["premium"] if paying else 0.0
        exp = (L * B.BETA * r["premium"] if paying else 0.0) + (B.ALPHA * r["premium"] if t == 0 else 0.0)
        bel += L * q * r["sum_assured"] * (1 + z[t + 1]) ** -(t + 1) + (exp - prem) * (1 + z[t]) ** -t
        L = (L - L * q) * (1 - W[t])
    return bel


def rec_bel_c(r, qm, qf, z, W):
    """후방 재귀(시점 0 현가 기준): U_t = D_t(E-Pr) + q S D_(t+1) + (1-q)(1-w) U_(t+1)."""
    tab = qm if r["sex"] == "M" else qf
    D = lambda t: (1 + z[t]) ** -t
    U = 0.0
    for t in range(int(r["term"]) - 1, -1, -1):
        q = tab[int(r["age"]) + t]
        paying = t < r["pay_term"]
        e = (B.BETA * r["premium"] if paying else 0.0) + (B.ALPHA * r["premium"] if t == 0 else 0.0)
        pr = r["premium"] if paying else 0.0
        U = D(t) * (e - pr) + q * r["sum_assured"] * D(t + 1) + (1 - q) * (1 - W[t]) * U
    return U


def main():
    if B.BASELINE != "v1":
        print("step4b는 기준선 v1(전 기간 5%)과의 비교용이다. v2에서는 건너뜀."); sys.exit(0)
    refresh = "--refresh" in sys.argv
    lt = B.load_lt()
    k, z = load_curve(refresh)
    hd = lapse_head()
    df, _ = B.generate(S.N, S.SEED, lt)
    qm, qf = lt["q_m"].tolist(), lt["q_f"].tolist()
    recs = df.to_dict("records")
    QB = qbar(df, lt)
    _, base = B.engine(df, lt)
    flat_z = np.full(B.MAXT + 1, B.I); flat_w = np.array(B.W, float)

    print(f"[금리] 국고채 수익률 {REF_DATE} (한국은행 ECOS 817Y002)")
    print(k[["만기(년)", "항목", "수익률(연%)"]].to_string(index=False))
    print(f"   모형 기준 할인율 3.00% 대비: 1년 {z[1]*100:.2f}%, 5년 {z[5]*100:.2f}%, 10년 {z[10]*100:.2f}%, 20년 {z[20]*100:.2f}%")
    print(f"[해지율] FISIS 생보 {hd['회사수']}개사, 기준 {hd['기준']}: 1년차 {hd['중앙'][0]*100:.2f}% (25~75분위 {hd['25분위'][0]*100:.1f}~{hd['75분위'][0]*100:.1f}), "
          f"2년차 {hd['중앙'][1]*100:.2f}% ({hd['25분위'][1]*100:.1f}~{hd['75분위'][1]*100:.1f}); 3년차 이후는 공개 자료 없음(가정)")

    scen = [("할인: 국고채 곡선", dict(z=z, W=flat_w), {"curve": z}),
            ("해지: 공시 중앙값 + 후반 5%", dict(z=flat_z, W=wvec(hd["중앙"], .05)), {"W": wvec(hd["중앙"], .05)}),
            ("해지: 공시 25분위 + 후반 5%", dict(z=flat_z, W=wvec(hd["25분위"], .05)), {"W": wvec(hd["25분위"], .05)}),
            ("해지: 공시 75분위 + 후반 5%", dict(z=flat_z, W=wvec(hd["75분위"], .05)), {"W": wvec(hd["75분위"], .05)}),
            ("해지: 공시 중앙값 + 후반 3%", dict(z=flat_z, W=wvec(hd["중앙"], .03)), {"W": wvec(hd["중앙"], .03)}),
            ("해지: 공시 중앙값 + 후반 8%", dict(z=flat_z, W=wvec(hd["중앙"], .08)), {"W": wvec(hd["중앙"], .08)}),
            ("해지: 공시 중앙값 + 후반 12%", dict(z=flat_z, W=wvec(hd["중앙"], .12)), {"W": wvec(hd["중앙"], .12)}),
            ("해지: 공시 같은 집단 중앙값(2024~26 통합, 8년차~7년차 유지)", dict(z=flat_z, W=cohort_curve("중앙값")), {"W": cohort_curve("중앙값")}),
            ("해지: 2026년 공시 파일만", dict(z=flat_z, W=cohort_curve(None, year=2026)), {"W": cohort_curve(None, year=2026)}),
            ("해지: 2024년 공시 파일만", dict(z=flat_z, W=cohort_curve(None, year=2024)), {"W": cohort_curve(None, year=2024)}),
            ("해지: 사망 이중계상 제외(이탈률 - 평균 사망률)", dict(z=flat_z, W=np.maximum(cohort_curve("중앙값") - QB, 0)), {"W": np.maximum(cohort_curve("중앙값") - QB, 0)}),
            ("해지: 통합 곡선 + 8년차 이후 5%", dict(z=flat_z, W=cohort_curve("중앙값", tail=.05)), {"W": cohort_curve("중앙값", tail=.05)}),
            ("해지: 통합 곡선 + 8년차 이후 12%", dict(z=flat_z, W=cohort_curve("중앙값", tail=.12)), {"W": cohort_curve("중앙값", tail=.12)}),
            ("해지: 공시 같은 집단 25분위", dict(z=flat_z, W=cohort_curve("25분위")), {"W": cohort_curve("25분위")}),
            ("해지: 공시 같은 집단 75분위", dict(z=flat_z, W=cohort_curve("75분위")), {"W": cohort_curve("75분위")}),
            ("결합: 국고채 곡선 + 같은 집단 중앙값", dict(z=z, W=cohort_curve("중앙값")), {"curve": z, "W": cohort_curve("중앙값")}),
            ("결합: 국고채 곡선 + 공시 중앙값 + 후반 5%", dict(z=z, W=wvec(hd["중앙"], .05)), {"curve": z, "W": wvec(hd["중앙"], .05)})]
    rows, ok = [], True
    for name, ind, mut in scen:
        _, bel = B.engine(df, lt, mut=mut)
        a = np.array([ind_bel_c(r, qm, qf, **ind) for r in recs])
        b = np.array([rec_bel_c(r, qm, qf, **ind) for r in recs])
        d1, d2 = np.abs(bel.values - a).max(), np.abs(bel.values - b).max()
        ok &= max(d1, d2) <= TOL
        dl = bel - base
        rows.append({"시나리오": name, "BEL 합계 변화(원)": dl.sum(), "계약당 평균(원)": dl.mean(), "증가 계약 비율": float((dl > 0).mean()),
                     "반복문 재계산 최대차이(원)": d1, "후방 재귀 최대차이(원)": d2})
    res = pd.DataFrame(rows)
    res.to_csv(OUTD / "public_data_scenarios.csv", index=False, encoding="utf-8-sig")
    print(res.to_string(index=False, float_format=lambda x: f"{x:,.4f}"))
    print("   별도 구현 두 가지와 대조:", "일치" if ok else "불일치")

    # 대표 계약을 노트북 parts()로 대조 (현물이자율 배열 / 연도별 해지율 배열 입력)
    parts = S.load_parts(); P0 = float(json.load(open(B.BASE / "scalars.json"))["P0"])
    rep = pd.DataFrame([{"source_row_id": 1, "policy_no": "REP", "sex": "M", "age": 40, "term": 20, "pay_term": 20, "sum_assured": 100_000_000, "premium": P0}])
    rows2, ok2 = [], True
    for name, ind, mut in scen:
        e = B.engine(rep, lt, mut=mut)[1].iloc[0]
        c, a, _ = parts(ind["W"][:20], ind["z"][:21])
        p = c + P0 * (B.BETA * a + B.ALPHA) - P0 * a
        rows2.append((name, e, p, abs(e - p))); ok2 &= abs(e - p) <= TOL
    r2 = pd.DataFrame(rows2, columns=["시나리오", "엔진", "parts()", "차이(원)"])
    r2.to_csv(OUTD / "public_data_vs_parts.csv", index=False, encoding="utf-8-sig")
    print(r2.to_string(index=False, float_format=lambda x: f"{x:,.4f}"))
    print("   대표 계약 parts() 대조:", "일치" if ok2 else "불일치")
    json.dump({"ref_date": REF_DATE, "lapse_head": hd}, open(OUTD / "public_data_params.json", "w"), ensure_ascii=False, indent=1)
    print("4단계 보강 판정:", "통과" if ok and ok2 else "실패")
    sys.exit(0 if ok and ok2 else 1)


if __name__ == "__main__":
    main()
