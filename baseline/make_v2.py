"""기준선 v2: 해지율을 공시 곡선(2024~2026 세 해 통합)으로 바꾸고 α·보험료를 다시 산출한다. v1(원본)은 건드리지 않는다.

  python baseline/make_v2.py            # baseline/v2/ 를 만든다(이미 있으면 저장된 값과 비교만 하고 차이가 있으면 종료코드 1)
  python baseline/make_v2.py --freeze   # baseline/v2/ 를 새로 저장

v1 대비 바뀐 것은 해지율뿐이다: 생보협회 공시(2024·2025·2026년 2분기)에서 같은 가입 집단을 추적해 만든 1~7년차 이탈률의 회사·연도 통합 중앙값, 8년차 이후는 7년차 값 유지.
이에 따라 초기비 계수 α(평생 사업비율 15%가 되도록)와 기준 보험료 P0(수지상등)도 같은 정의로 다시 구한다. 사망률·할인율 3%·유지비 β 5%는 그대로다.
계산은 노트북의 parts() 함수(원본 모형)를 그대로 쓴다.
"""
import hashlib, json, platform, subprocess, sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
V1, V2 = ROOT / "baseline" / "v1", ROOT / "baseline" / "v2"
sys.path.insert(0, str(ROOT / "verification")); sys.path.insert(0, str(ROOT / "verification" / "public_lapse"))
import same_cohort_hazard as SC

BETA, R0, I_BASE, TERM, AGE0, S = 0.05, 0.15, 0.03, 20, 40, 100_000_000
FILES = ["scalars.json", "base_contract_cashflow.csv", "bel_by_valuation_year.csv"]
TOL = 1e-9


def load_parts():
    import nbformat
    nb = nbformat.read(ROOT / "term_life_bel_sensitivity.ipynb", as_version=4)
    src = next("".join(c.source) for c in nb.cells if c.cell_type == "code" and "def parts(" in "".join(c.source))
    fn = src[src.index("def parts("):src.index("c0, a0, g0")]
    lt = pd.read_csv(V1 / "input_life_table_kosis.csv", encoding="utf-8-sig")
    ns = {"pd": pd, "np": np, "q_map": dict(zip(lt["age"], lt["q_m"])), "AGE0": AGE0, "TERM": TERM, "S_ASSURED": S}
    exec(fn, ns)
    return ns["parts"], lt


def build():
    parts, lt = load_parts()
    med = SC.summary().set_index("경과연도")["중앙값"].reindex(range(1, 8)).values
    w = np.array(list(med) + [med[-1]] * (TERM - 7))
    c0, a0, g0 = parts(w, I_BASE)
    ALPHA = (R0 - BETA) * a0
    P0 = c0 / (a0 - BETA * g0 - ALPHA)
    t = np.arange(TERM)
    q = pd.Series(AGE0 + t).map(dict(zip(lt["age"], lt["q_m"]))).values
    L = np.concatenate([[1.0], np.cumprod((1 - q) * (1 - w))[:-1]])
    d = L * q; l = (L - d) * w
    v_b = (1 + I_BASE) ** -t; v_e = (1 + I_BASE) ** -(t + 1.0)
    cf = pd.DataFrame({"경과연도": t, "연령": AGE0 + t, "사망률": q, "해지율": w, "연초유지": L, "사망": d, "해지": l, "연말유지": L - d - l,
                       "보험료": L * P0, "유지비(β·P)": L * BETA * P0, "초기비(α·P)": np.where(t == 0, ALPHA * P0, 0.0),
                       "보험금": d * S, "v_연초": v_b, "v_연말": v_e})
    cf["PV보험금"] = cf["보험금"] * v_e; cf["PV보험료"] = cf["보험료"] * v_b
    cf["PV사업비"] = (cf["유지비(β·P)"] + cf["초기비(α·P)"]) * v_b
    vb = []
    for k in range(TERM):
        s = cf.iloc[k:]
        pc = (s["보험금"] * (1 + I_BASE) ** -(s["경과연도"] - k + 1.0)).sum()
        pp = (s["보험료"] * (1 + I_BASE) ** -(s["경과연도"] - k * 1.0)).sum()
        pe = ((s["유지비(β·P)"] + s["초기비(α·P)"]) * (1 + I_BASE) ** -(s["경과연도"] - k * 1.0)).sum()
        vb.append({"평가 경과연도": k, "잔여기간": TERM - k, "연령": AGE0 + k, "평가시점 유지계약": L[k], "PV보험금": pc, "PV사업비": pe, "PV보험료": pp,
                   "BEL(집단)": pc + pe - pp, "BEL(유지계약 1건당)": (pc + pe - pp) / L[k]})
    bel0 = cf["PV보험금"].sum() + cf["PV사업비"].sum() - cf["PV보험료"].sum()
    sc = {"P0": repr(float(P0)), "ALPHA": repr(float(ALPHA)), "a0": repr(float(a0)), "c0": repr(float(c0)), "BEL_base": repr(float(bel0)),
          "PV_claims": repr(float(cf["PV보험금"].sum())), "PV_premium": repr(float(cf["PV보험료"].sum())), "PV_expense": repr(float(cf["PV사업비"].sum())),
          "W_VEC": [repr(float(x)) for x in w], "LAPSE_SRC": "생보협회 공시 2024~2026년 2분기, 같은 가입 집단 방식 1~7년차 회사·연도 통합 중앙값, 8년차 이후 7년차 값 유지, 금감원 FISIS 대조로 불일치 파일 제외",
          "LT_SOURCE": "baseline/v1 과 동일(통계청 완전생명표 2025)"}
    return sc, cf, pd.DataFrame(vb)


def main():
    sc, cf, vb = build()
    if "--freeze" in sys.argv or not V2.exists():
        V2.mkdir(exist_ok=True)
        for f in ["input_life_table_kosis.csv"]:
            (V2 / f).write_bytes((V1 / f).read_bytes())
        (V2 / "input_klia_persistency_panel.csv").write_bytes((ROOT / "verification/public_lapse/input_klia_persistency_panel.csv").read_bytes())
        json.dump(sc, open(V2 / "scalars.json", "w"), ensure_ascii=False, indent=1)
        cf.to_csv(V2 / "base_contract_cashflow.csv", index=False, encoding="utf-8-sig")
        vb.to_csv(V2 / "bel_by_valuation_year.csv", index=False, encoding="utf-8-sig")
        sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
        man = {"baseline": "v2", "frozen_on": str(date.today()), "based_on": "v1 에서 해지율만 변경, α·P0 재산출",
               "source_commit": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip(),
               "notebook_sha256": sha(ROOT / "term_life_bel_sensitivity.ipynb"),
               "inputs_sha256": {"input_life_table_kosis.csv": sha(V2 / "input_life_table_kosis.csv"),
                                 "input_klia_persistency_panel.csv": sha(V2 / "input_klia_persistency_panel.csv")},
               "environment": {"python": platform.python_version(), "pandas": pd.__version__, "numpy": np.__version__}}
        json.dump(man, open(V2 / "manifest.json", "w"), ensure_ascii=False, indent=1)
        print("baseline/v2 저장")
    old = json.load(open(V2 / "scalars.json"))
    bad = [k for k in ("P0", "ALPHA", "a0", "c0") if abs(float(old[k]) - float(sc[k])) > TOL * max(1, abs(float(sc[k])))]
    cfo = pd.read_csv(V2 / "base_contract_cashflow.csv", encoding="utf-8-sig")
    dcf = float(np.abs(cfo.to_numpy(float) - cf.to_numpy(float)).max())
    print(f"v2 재생성 비교: 스칼라 불일치 {bad or '없음'}, 현금흐름 최대 차이 {dcf:.2e}")
    print(f"P0 v1 {float(json.load(open(V1/'scalars.json'))['P0']):,.2f} -> v2 {float(sc['P0']):,.2f}, "
          f"α v1 {float(json.load(open(V1/'scalars.json'))['ALPHA']):.4f} -> v2 {float(sc['ALPHA']):.4f}, BEL(기준) {float(sc['BEL_base']):.2e}")
    ok = not bad and dcf <= 1e-6 and abs(float(sc["BEL_base"])) < 1e-6
    print("기준선 v2 판정:", "일치" if ok else "불일치")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
