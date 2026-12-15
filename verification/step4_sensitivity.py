"""4단계: 가정 변경 민감도와 1년 BEL 변동 분석, 그리고 그 검증.

  python verification/step4_sensitivity.py

A) 민감도: 보험료는 계약에 적힌 값(고정)으로 두고 가정만 바꿔 BEL 변화액(원)을 낸다.
   기준 BEL은 수지상등 보험료 때문에 0 근처라서 '변화율(%)'은 정의되지 않는다. 변화액과 보험료 현가 대비 비율로 보고한다.
B) 1년 BEL 변동: 기초 BEL(t=0) -> 예상 기말 -> 관측 반영 -> 가정 변경 -> 기말 BEL(t=1).
   '미설명 차이' = 기말을 따로 직접 재계산한 값 - (기초 + 단계별 변동 합). 0이어야 하는 이유와 0이 증명하지 못하는 것은 README_step4.md 참고.
검증 3종: (1) 순수 파이썬 독립 재계산과 계약별 대조 (2) 노트북 parts()로 대표 계약 대조 (3) 오류를 넣어 미설명 차이가 반응하는지(변이 시험)
"""
import json, sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import bulk_validation as B

OUT = B.OUT.parent / ("step4_out" if B.BASELINE == "v1" else f"step4_out_{B.BASELINE}")
N, SEED = 10000, 20261215
TOL = 0.01          # 계약별 금액 허용오차(원), 3단계와 같다
TOL_SUM = 0.001     # 집계 칸 허용오차(원)

# 민감도 시나리오: (이름, engine mut, 독립 계산 인자)
SCEN = [
    ("사망률 x0.9", {"q_mult": 0.9}, dict(qmult=0.9)),
    ("사망률 x1.1", {"q_mult": 1.1}, dict(qmult=1.1)),
    ("해지율 x0.6", {"W": B.W * 0.6}, dict(W=B.W * 0.6)),     # v1(전 기간 5%)에서는 3%
    ("해지율 x1.6", {"W": B.W * 1.6}, dict(W=B.W * 1.6)),     # v1에서는 8%
    ("할인율 -1%p", {"I": 0.02}, dict(I=0.02)),
    ("할인율 +1%p", {"I": 0.04}, dict(I=0.04)),
    ("사업비 x0.9", {"beta_mult": 0.9, "alpha_mult": 0.9}, dict(bm=0.9, am=0.9)),
    ("사업비 x1.1", {"beta_mult": 1.1, "alpha_mult": 1.1}, dict(bm=1.1, am=1.1)),
]

# 1년 변동 시나리오(전부 가정한 값이며 실제 경험 자료가 아니다)
OBS = {"q_mult": 1.2, "W": B.W * 1.6}                 # 첫해 관측: 사망 120%, 해지 기준의 160%(v1에서는 8%)
NEW = {"q_mult": 1.1, "W": B.W * 1.2, "I": 0.02}      # 연말 가정 변경: 사망 110%, 해지 기준의 120%(v1에서는 6%), 할인율 2%


def wshift(w):
    """t=1 시점 평가용 해지율: 1년이 지났으므로 경과연도 1부터 시작한다."""
    a = np.broadcast_to(np.asarray(w, float), (B.MAXT,))
    return np.append(a[1:], a[-1])


# ------------------------------------------------------------------ 독립 재계산 (순수 파이썬)
def ind_bel(r, qm, qf, I=B.I, W=B.W, qmult=1.0, bm=1.0, am=1.0, shift=0, alpha=B.ALPHA):
    """shift년 시점의 BEL (유지계약 1건 기준, 연초 수납 전). shift>0이면 초기비 없음."""
    tab = qm if r["sex"] == "M" else qf
    L, bel = 1.0, 0.0
    for t in range(int(r["term"]) - shift):
        q = min(tab[int(r["age"]) + shift + t] * qmult, 1.0)
        paying = (t + shift) < r["pay_term"]
        prem = L * r["premium"] if paying else 0.0
        exp = (L * B.BETA * bm * r["premium"] if paying else 0.0) + (alpha * am * r["premium"] if (t + shift) == 0 else 0.0)
        bel += L * q * r["sum_assured"] * (1 + I) ** -(t + 1) + (exp - prem) * (1 + I) ** -t
        L = (L - L * q) * (1 - (W[t + shift] if hasattr(W, "__len__") else W))
    return bel


def shifted(df):
    """t=1 시점 평가용 계약: 연령 +1, 보험기간 -1, 잔여 납입기간."""
    d = df.copy()
    d["age"] += 1; d["term"] -= 1; d["pay_term"] = np.maximum(d["pay_term"] - 1, 0)
    return d


# ------------------------------------------------------------------ A) 민감도
def run_sensitivity(df, lt, base):
    rows, cells = [], []
    qm, qf = lt["q_m"].tolist(), lt["q_f"].tolist()
    recs = df.to_dict("records")
    for name, mut, ind in SCEN:
        _, bel = B.engine(df, lt, mut=mut)
        d = bel - base
        ref = np.array([ind_bel(r, qm, qf, **ind) for r in recs])
        diff = np.abs(bel.values - ref)
        rows.append({"시나리오": name, "계약수": len(df), "BEL 합계 변화(원)": d.sum(), "계약당 평균 변화(원)": d.mean(),
                     "변화 증가 계약 비율": float((d > 0).mean()), "독립 재계산 최대차이(원)": diff.max(),
                     "계약별 허용오차 초과": int((diff > TOL).sum())})
        g = df.assign(d=d.values, ref=ref - base.values, band=(df["age"] // 10) * 10).groupby(["band", "term"])
        c = g.agg(계약수=("d", "size"), 변화합계=("d", "sum"), 독립변화합계=("ref", "sum")).reset_index()
        c["칸 차이"] = (c["변화합계"] - c["독립변화합계"]).abs()
        c.insert(0, "시나리오", name)
        cells.append(c)
    return pd.DataFrame(rows), pd.concat(cells, ignore_index=True)


# ------------------------------------------------------------------ B) 1년 BEL 변동
def walk(df, lt, base_bel, cf0, mutation=None):
    """계약별 변동 단계와 미설명 차이. mutation은 시험용 오류(탐지력 확인)."""
    m = mutation or {}
    I0 = B.I
    ids = df["source_row_id"]
    y0 = cf0[cf0["t"] == 0].set_index("source_row_id").reindex(ids)
    L1 = cf0[cf0["t"] == 1].set_index("source_row_id")["유지계약"].reindex(ids).fillna(0.0)
    sh = shifted(df)
    cfo, _ = B.engine(df, lt, mut=OBS)
    y0o = cfo[cfo["t"] == 0].set_index("source_row_id").reindex(ids)
    L1o = cfo[cfo["t"] == 1].set_index("source_row_id")["유지계약"].reindex(ids).fillna(0.0)
    sh_in = sh.assign(pay_term=df["pay_term"]) if m.get("pay_not_shifted") else sh   # 오류 삽입: 잔여 납입기간 미조정
    nm = lambda **k: {"no_alpha": True, **k}
    V_old = B.engine(sh_in, lt, mut=nm(W=wshift(B.W)))[1].reindex(ids).values if len(sh_in) else np.array([])
    seq = [("사망률", {"q_mult": NEW["q_mult"], "W": wshift(B.W)}), ("해지율", {"q_mult": NEW["q_mult"], "W": wshift(NEW["W"])}),
           ("할인율", {"q_mult": NEW["q_mult"], "W": wshift(NEW["W"]), "I": NEW["I"]})]
    Vs = [B.engine(sh_in, lt, mut=nm(**k))[1].reindex(ids).values for _, k in seq]
    V_new = Vs[-1]
    bel0 = base_bel.reindex(ids).values
    E0, Pr0 = y0["사업비"].values, y0["보험료"].values
    claim_exp, claim_obs = y0["보험금"].values, y0o["보험금"].values
    L1e, L1a = L1.values, L1o.values
    s1 = -(E0 - Pr0)
    s2 = (0.0 if m.get("no_interest") else I0) * (bel0 + s1)
    s3 = -claim_exp
    exp_end = bel0 + s1 + s2 + s3
    s4 = (L1a - L1e) * V_old          # 관측과 예상의 생존계약 수 차이 x 남은 의무. 초과 지급 보험금은 현금 손익이라 BEL 변동이 아니다
    if m.get("obs_wrong_inforce"):
        s4 = 0.0 * s4
    steps_new = [L1a * (Vs[0] - V_old), L1a * (Vs[1] - Vs[0]), L1a * (Vs[2] - Vs[1])]
    direct = L1a * V_new                          # 기말 BEL: 기초와 무관하게 따로 직접 재계산
    total_steps = s1 + s2 + s3 + s4 + sum(steps_new)
    out = pd.DataFrame({"source_row_id": ids.values, "기초 BEL": bel0, "연초 수납 반영": s1, "이자 부리": s2, "예상 보험금 지급": s3,
                        "예상 기말 BEL": exp_end, "관측 차이": s4, "가정변경 사망률": steps_new[0], "가정변경 해지율": steps_new[1],
                        "가정변경 할인율": steps_new[2], "기말 BEL(직접)": direct, "참고: 초과 지급 보험금(BEL 밖)": claim_obs - claim_exp})
    out["미설명 차이"] = direct - (bel0 + total_steps)
    return out


def walk_summary(w):
    cols = ["기초 BEL", "연초 수납 반영", "이자 부리", "예상 보험금 지급", "예상 기말 BEL", "관측 차이",
            "가정변경 사망률", "가정변경 해지율", "가정변경 할인율", "기말 BEL(직접)", "미설명 차이", "참고: 초과 지급 보험금(BEL 밖)"]
    return w[cols].sum().rename("합계(원)").to_frame()


# ------------------------------------------------------------------ 대표 계약을 노트북 parts()로 대조
def load_parts():
    import nbformat
    nb = nbformat.read(B.ROOT / "term_life_bel_sensitivity.ipynb", as_version=4)
    src = next("".join(c.source) for c in nb.cells if c.cell_type == "code" and "def parts(" in "".join(c.source))
    fn = src[src.index("def parts("):src.index("c0, a0, g0")]
    lt = B.load_lt()
    ns = {"pd": pd, "np": np, "q_map": dict(zip(lt["age"], lt["q_m"])), "AGE0": 40, "TERM": 20, "S_ASSURED": 100_000_000}
    exec(fn, ns)
    return ns["parts"]


def rep_contract_check(lt):
    """40세 남 20년 전기납 1억, P0: 엔진 대 노트북 parts() (시나리오별 BEL과 1년 변동)."""
    sc = json.load(open(B.BASE / "scalars.json")); P0 = float(sc["P0"])
    parts = load_parts()
    df = pd.DataFrame([{"source_row_id": 1, "policy_no": "REP", "sex": "M", "age": 40, "term": 20, "pay_term": 20,
                        "sum_assured": 100_000_000, "premium": P0}])
    def bel_parts(w, i, qm=1.0, bm=1.0, am=1.0, age0=40, n=20, alpha=True):
        c, a, _ = parts(w, i, qmult=qm, age0=age0, n=n)
        return c + P0 * (B.BETA * bm * a + (B.ALPHA * am if alpha else 0.0)) - P0 * a
    res = []
    for name, mut, _ in [("기준", {}, None)] + SCEN:
        w, i = mut.get("W", B.W), mut.get("I", B.I)
        e = B.engine(df, lt, mut=mut)[1].iloc[0]
        p = bel_parts(w, i, mut.get("q_mult", 1.0), mut.get("beta_mult", 1.0), mut.get("alpha_mult", 1.0))
        res.append((name, e, p, abs(e - p)))
    # 1년 변동의 직접 기말값: parts()로 t=1 시점 BEL
    v_new = bel_parts(wshift(NEW["W"])[:19], NEW["I"], NEW["q_mult"], age0=41, n=19, alpha=False)
    v_old = bel_parts(wshift(B.W)[:19], B.I, 1.0, age0=41, n=19, alpha=False)
    cf0, base = B.engine(df, lt)
    w = walk(df, lt, base, cf0)
    L1a = B.engine(df, lt, mut=OBS)[0].query("t==1")["유지계약"].iloc[0]
    res.append(("1년 기말(가정변경 후) 직접값", w["기말 BEL(직접)"].iloc[0], L1a * v_new, abs(w["기말 BEL(직접)"].iloc[0] - L1a * v_new)))
    res.append(("t=1 기준 BEL(parts, 참고)", v_old, v_old, 0.0))
    return pd.DataFrame(res, columns=["항목", "엔진", "parts()", "차이(원)"]), w


# ------------------------------------------------------------------ 변이 시험
def mutation_check(df, lt, base, cf0):
    base_w = walk(df, lt, base, cf0)
    base_u = base_w["미설명 차이"].abs().max()
    rows = [("오류 없음", "-", base_u, int((base_w["미설명 차이"].abs() > TOL).sum()))]
    for name, desc, m in [
        ("이자 부리 누락", "예상 기말 단계에서 이자를 안 붙임", {"no_interest": True}),
        ("관측 단계 누락", "관측 차이(생존계약 수 차이)를 아예 반영하지 않음", {"obs_wrong_inforce": True}),
        ("잔여 납입기간 미조정", "t=1 평가에서 납입기간을 줄이지 않음(입력 가공 오류)", {"pay_not_shifted": True}),
    ]:
        w = walk(df, lt, base, cf0, mutation=m)
        rows.append((name, desc, w["미설명 차이"].abs().max(), int((w["미설명 차이"].abs() > TOL).sum())))
    return pd.DataFrame(rows, columns=["시험", "내용", "미설명 차이 최대(원)", "허용오차 초과 계약수"]), base_w


def main():
    OUT.mkdir(exist_ok=True)
    lt = B.load_lt()
    df, meta = B.generate(N, SEED, lt)
    cf0, base = B.engine(df, lt)
    ok = True

    sens, cells = run_sensitivity(df, lt, base)
    sens.to_csv(OUT / "sensitivity_scenarios.csv", index=False, encoding="utf-8-sig")
    cells.to_csv(OUT / "sensitivity_by_cell.csv", index=False, encoding="utf-8-sig")
    cell_max = cells["칸 차이"].max()
    print("[A] 민감도 (계약 %d건, 보험료 고정)" % N)
    print(sens.to_string(index=False, float_format=lambda x: f"{x:,.4f}"))
    a_ok = int(sens["계약별 허용오차 초과"].sum()) == 0 and cell_max <= TOL_SUM
    print(f"   독립 재계산: 계약별 허용오차 초과 {int(sens['계약별 허용오차 초과'].sum())}건, 칸별 최대 차이 {cell_max:.2e}원 -> {'일치' if a_ok else '불일치'}")

    rep, rw = rep_contract_check(lt)
    rep.to_csv(OUT / "representative_vs_parts.csv", index=False, encoding="utf-8-sig")
    r_ok = rep["차이(원)"].max() <= TOL
    print("[A2] 대표 계약: 엔진 대 노트북 parts()")
    print(rep.to_string(index=False, float_format=lambda x: f"{x:,.6f}"))
    print(f"   최대 차이 {rep['차이(원)'].max():.2e}원 -> {'일치' if r_ok else '불일치'}")

    w = walk(df, lt, base, cf0)
    w.to_csv(OUT / "walk_by_contract.csv", index=False, encoding="utf-8-sig")
    walk_summary(w).to_csv(OUT / "walk_total.csv", encoding="utf-8-sig")
    g = w.merge(df[["source_row_id", "age", "term"]], on="source_row_id").assign(band=lambda x: (x["age"] // 10) * 10)
    g.groupby(["band", "term"]).sum(numeric_only=True).drop(columns=["source_row_id", "age"]).to_csv(OUT / "walk_by_cell.csv", encoding="utf-8-sig")
    print("[B] 1년 BEL 변동 합계(원)")
    print(walk_summary(w).to_string(float_format=lambda x: f"{x:,.2f}"))
    qm, qf = lt["q_m"].tolist(), lt["q_f"].tolist()
    sh = shifted(df).to_dict("records")
    L1a = B.engine(df, lt, mut=OBS)[0].query("t==1").set_index("source_row_id")["유지계약"].reindex(df["source_row_id"]).values
    ref = np.array([L * ind_bel(r, qm, qf, I=NEW["I"], W=wshift(NEW["W"]), qmult=NEW["q_mult"], shift=0, alpha=0.0) for L, r in zip(L1a, sh)])
    d_end = np.abs(w["기말 BEL(직접)"].values - ref).max()
    u = w["미설명 차이"].abs().max()
    w_ok = u <= TOL and d_end <= TOL
    print(f"   미설명 차이 최대 {u:.2e}원(계약별), 합계 {w['미설명 차이'].sum():.2e}원; 기말 직접값 독립 재계산 최대차이 {d_end:.2e}원 -> {'일치' if w_ok else '불일치'}")

    mt, _ = mutation_check(df, lt, base, cf0)
    mt.to_csv(OUT / "walk_mutation.csv", index=False, encoding="utf-8-sig")
    print("[C] 변동 분석 오류 삽입 시험")
    print(mt.to_string(index=False, float_format=lambda x: f"{x:,.4f}"))
    m_ok = (mt.iloc[0]["허용오차 초과 계약수"] == 0) and all(mt.iloc[1:]["허용오차 초과 계약수"] > 0)
    print(f"   -> {'오류 삽입 3종 모두 미설명 차이로 드러남' if m_ok else '일부 놓침'}")

    ok = a_ok and r_ok and w_ok and m_ok
    print("4단계 판정:", "통과" if ok else "실패")
    json.dump({"N": N, "SEED": SEED, "OBS": {k: (list(map(float, v)) if hasattr(v, "__len__") else v) for k, v in OBS.items()}, "NEW": {k: (list(map(float, v)) if hasattr(v, "__len__") else v) for k, v in NEW.items()}, "scenarios": [s[0] for s in SCEN]}, open(OUT / "step4_params.json", "w"), ensure_ascii=False, indent=1)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
