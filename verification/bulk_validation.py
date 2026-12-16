"""3단계: 가상 계약 100건·10,000건으로 확대하고 오류 탐지 능력을 시험한다.

  python verification/bulk_validation.py --n 100 10000 --seed 20261215

구성
  generate()   난수 시드와 생성 조건을 기록해 가상 계약을 만든다. 원천 행 번호(source_row_id)와 계약번호(policy_no)를 따로 둔다.
  engine()     산출모형(벡터 계산). 시험용으로 오류를 심을 수 있다.
  validate()   별도 구현 재계산(같은 규칙서를 따름, 규칙 자체의 오류는 못 잡음): 순수 파이썬 반복문으로 입력 대사·계약별 재계산·집계 대사를 한다. 정답표를 입력받지 않는다.
  evaluate()   실행이 끝난 뒤에만 정답표와 비교해 탐지·누락·오탐을 센다.
  sample_excel() 경계 사례 표본을 Excel 수식으로 독립 재산출해 산출모형과 1원 단위로 대조한다.

계산 규칙은 baseline/README.md와 같다(연 단위, 연초 보험료·사업비, 연말 보험금, 사망 후 해지).
3단계에서 추가된 규칙: 납입기간(pay_term) <= 보험기간. 유지비는 납입된 보험료에 비례(β x 보험료), 초기비 α·P는 첫해 1회.
"""
import argparse, json, os, sys, time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
BASELINE = os.environ.get("BEL_BASELINE", "v1")     # 기준선 선택: v1(해지율 5% 고정) 또는 v2(공시 해지율 곡선)
BASE = ROOT / "baseline" / BASELINE
OUT = ROOT / "verification" / ("bulk_out" if BASELINE == "v1" else f"bulk_out_{BASELINE}")
MAXT = 20
_SC = json.load(open(BASE / "scalars.json"))
I, BETA = 0.03, 0.05                    # 할인율, 유지비율
W = np.array([float(x) for x in _SC["W_VEC"]]) if "W_VEC" in _SC else np.full(MAXT, 0.05)   # 경과연도별 기준 해지율(v1: 전 기간 5%)
ALPHA = float(_SC["ALPHA"])
TOL_AMT, TOL_RATE = 0.01, 1e-9   # 계약별 금액 허용오차(원), 율·건수 허용오차
TOL_AGG = 0.001                   # 집계 칸별 합계 차이 허용오차(원): 계약별 기준 아래로 숨은 쏠림 검출용
ITEMS = ["사망률", "해지건수", "유지계약", "보험료", "보험금", "사업비", "현가순유출"]   # 처음 달라진 항목을 찾는 순서
REQUIRED = ["policy_no", "sex", "age", "term", "pay_term", "sum_assured", "premium"]


def load_lt():
    lt = pd.read_csv(BASE / "input_life_table_kosis.csv", encoding="utf-8-sig").sort_values("age")
    assert list(lt["age"]) == list(range(len(lt))), "생명표 연령이 0부터 연속이 아님"
    return lt


# ------------------------------------------------------------------ 생성
def generate(n, seed, lt):
    rng = np.random.default_rng(seed)
    term = rng.choice([10, 15, 20], n)
    age = rng.integers(20, 61, n)
    pay = np.where(rng.random(n) < 0.6, term, np.minimum(rng.choice([5, 10, 15], n), term))
    df = pd.DataFrame({
        "source_row_id": np.arange(1, n + 1), "policy_no": [f"P{i:06d}" for i in range(1, n + 1)],
        "sex": rng.choice(["M", "F"], n), "age": age, "term": term, "pay_term": pay,
        "sum_assured": rng.choice([50_000_000, 100_000_000, 200_000_000, 300_000_000], n)})
    # 보험료: 기준 가정의 수지상등 보험료에 가격 편차(±10%)를 준 입력값. 이후 검증에서는 고정 입력이다.
    eq = np.zeros(n)
    c, a = _pv_vectors(df, lt)
    eq = c / (a * (1 - BETA) - ALPHA)
    df["premium"] = np.round(eq * rng.uniform(0.9, 1.1, n), 2)
    meta = {"n": n, "seed": seed, "age": "20~60 균등", "term": "10/15/20 균등", "pay_term": "60% 전기납, 40% 5/10/15년(보험기간 이하)",
            "sum_assured": "5천만/1억/2억/3억", "sex": "M/F", "premium": "수지상등 보험료 x U(0.9,1.1), 소수 둘째 자리"}
    return df, meta


def _pv_vectors(df, lt):
    """수지상등 보험료 산출용: 보험금 현가 c, 납입기간 연금현가 a (계약당 보험료 1 기준)."""
    t = np.arange(MAXT)[None, :]
    act = t < df["term"].values[:, None]
    ageidx = np.clip(df["age"].values[:, None] + t, 0, len(lt) - 1)
    q = np.where((df["sex"].to_numpy(dtype=object)[:, None]) == "M", lt["q_m"].values[ageidx], lt["q_f"].values[ageidx]) * act
    L = np.ones_like(q)
    for k in range(1, MAXT):
        L[:, k] = L[:, k - 1] * (1 - q[:, k - 1]) * (1 - W[k - 1])
    vb, ve = (1 + I) ** -t, (1 + I) ** -(t + 1.0)
    c = (L * q * df["sum_assured"].values[:, None] * ve * act).sum(1)
    a = (L * vb * act * (t < df["pay_term"].values[:, None])).sum(1)
    return c, a


# ------------------------------------------------------------------ 산출모형
def engine(df, lt, faults=None, mut=None):
    """faults: {source_row_id: (유형, 연도)} 계약 단위 시험 오류. 유형: q_shift, lapse_omit, prem_after_end.
    mut: 전체 계약에 적용하는 '변이'(탐지력 시험용). 키: I, W, q_mult, no_alpha, alpha_every_year, no_expense, exp_after_pay,
         term_off, sex_swap, claim_vb, prem_ve, lapse_first, round_P, beta_mult, alpha_mult(4단계 사업비 민감도), curve(만기별 현물이자율), W를 연도별 배열로도 가능.
    반환: (현금흐름 long, 계약별 BEL)."""
    faults = faults or {}; mut = mut or {}
    Iv, Wv = mut.get("I", I), mut.get("W", W)
    alpha = 0.0 if mut.get("no_alpha") else ALPHA
    n = len(df); t = np.arange(MAXT)[None, :]
    term, pay = df["term"].values[:, None], df["pay_term"].values[:, None]
    act = (t < term - 1) if mut.get("term_off") else (t < term)
    shift = np.zeros(n, int); w = np.where(act, Wv, 0.0); paym = (t < pay)
    rid = df["source_row_id"].values
    pos = {r: i for i, r in enumerate(rid)}
    for r, fl in faults.items():              # 한 계약에 여러 오류를 심을 수 있도록 목록도 허용
        i = pos.get(r)
        if i is None:
            continue
        for kind, yr in (fl if isinstance(fl, list) else [fl]):
            if kind == "q_shift":
                shift[i] = 1                       # 사망률 참조 연령 한 살 밀림
            elif kind == "lapse_omit":
                w[i, yr] = 0.0                     # 해당 연도 해지 누락
            elif kind == "prem_after_end":
                paym[i, yr] = True                 # 납입 종료 다음 연도에도 수납
    ageidx = np.clip(df["age"].values[:, None] + t + shift[:, None], 0, len(lt) - 1)
    qm_a, qf_a = lt["q_m"].values, lt["q_f"].values
    if mut.get("sex_swap"):
        qm_a, qf_a = qf_a, qm_a
    q = np.where((df["sex"].to_numpy(dtype=object)[:, None]) == "M", qm_a[ageidx], qf_a[ageidx]) * act * mut.get("q_mult", 1.0)
    L = np.ones((n, MAXT))
    for k in range(1, MAXT):
        L[:, k] = L[:, k - 1] * (1 - q[:, k - 1]) * (1 - w[:, k - 1])
    L = L * act
    if mut.get("lapse_first"):                 # 해지를 사망보다 먼저 적용(순서 오류)
        lapse = L * w; death = (L - lapse) * q
    else:
        death = L * q; lapse = (L - death) * w
    P = df["premium"].values[:, None]
    if mut.get("round_P"):
        P = np.round(P)
    prem = L * P * paym * act
    claim = death * df["sum_assured"].values[:, None]
    pm_exp = act if mut.get("exp_after_pay") else paym
    exp = (0.0 if mut.get("no_expense") else L * BETA * mut.get("beta_mult", 1.0) * P * pm_exp) + (act if mut.get("alpha_every_year") else (t == 0)) * alpha * mut.get("alpha_mult", 1.0) * P
    vb, ve = (1 + Iv) ** -t, (1 + Iv) ** -(t + 1.0)
    if mut.get("curve") is not None:          # 만기별 현물이자율 z[0..MAXT] (z[t]는 t년 만기 연복리 현물이자율)
        z = np.asarray(mut["curve"], dtype=float)[None, :]
        vb, ve = (1 + z[:, :MAXT]) ** -t, (1 + z[:, 1:MAXT + 1]) ** -(t + 1.0)
    bel = (claim * (vb if mut.get("claim_vb") else ve) + exp * vb - prem * (ve if mut.get("prem_ve") else vb)).sum(1)
    mask = act
    rows = np.where(mask)
    cf = pd.DataFrame({"source_row_id": rid[rows[0]], "t": rows[1], "사망률": q[mask], "해지건수": lapse[mask], "유지계약": L[mask],
                       "보험료": prem[mask], "보험금": claim[mask], "사업비": exp[mask],
                       "현가순유출": (claim * (vb if mut.get("claim_vb") else ve) + exp * vb - prem * (ve if mut.get("prem_ve") else vb))[mask]})
    return cf, pd.Series(bel, index=rid, name="BEL")


def aggregate(df, bel):
    g = df.assign(BEL=bel.reindex(df["source_row_id"]).values, band=(df["age"] // 10) * 10)
    return g.groupby(["band", "term"])["BEL"].sum().rename("BEL").reset_index()


# ------------------------------------------------------------------ 별도 구현 재계산 (순수 파이썬, 산출모형 코드 미사용, 같은 규칙서)
ACC_COLS = ["source_row_id", "policy_no", "sex", "age", "term", "pay_term", "sum_assured", "premium"]


def _blank(v):
    if v is None:
        return True
    if isinstance(v, str):
        return v.strip() == ""
    try:
        return bool(pd.isna(v))
    except (TypeError, ValueError):
        return False


def _num(v):
    """유한한 숫자면 float, 아니면 None. 문자열·불리언·무한대·NaN은 숫자로 보지 않는다(조용히 변환하지 않음)."""
    if isinstance(v, (bool, np.bool_)) or not isinstance(v, (int, float, np.integer, np.floating)):
        return None
    v = float(v)
    return v if np.isfinite(v) else None


def _int(v):
    x = _num(v)
    return int(x) if x is not None and x == int(x) else None


def screen_inputs(src, nl):
    """입력 선별. 반환: (정상 반영 행 목록, 제외 목록 [(원천 행 번호 또는 None, 사유, 위치)]).
    사유는 첫 번째로 해당하는 규칙 하나만 적는다. 규칙 순서:
      필수값 누락 > 형식 오류 > 성별 값 오류 > 원천 행 번호 중복 > 계약번호 중복 > 납입·보험기간 오류 > 생명표 적용 연령 범위 밖 > 금액 오류"""
    accepted, excluded, seen_no, seen_id = [], [], set(), set()
    for pos, r in enumerate(src.to_dict("records")):
        rid = _int(r.get("source_row_id"))
        why = None
        if any(_blank(r.get(c)) for c in ACC_COLS):
            why = "필수값 누락"
        elif (rid is None or _int(r["age"]) is None or _int(r["term"]) is None or _int(r["pay_term"]) is None
              or _num(r["sum_assured"]) is None or _num(r["premium"]) is None or not isinstance(r["sex"], str)
              or isinstance(r["policy_no"], (bool, np.bool_)) or not isinstance(r["policy_no"], (str, int, np.integer))):
            why = "형식 오류"
        elif r["sex"] not in ("M", "F"):                       # 엄격 비교: 소문자·공백·다른 값은 조용히 여성으로 처리하지 않는다
            why = "성별 값 오류"
        else:
            key = str(r["policy_no"]).strip().upper()          # 공백·대소문자만 다른 같은 계약번호도 중복으로 본다
            age, term, pay = _int(r["age"]), _int(r["term"]), _int(r["pay_term"])
            S, P = _num(r["sum_assured"]), _num(r["premium"])
            if rid in seen_id:
                why = "원천 행 번호 중복"
            elif key in seen_no:
                why = "계약번호 중복"
            elif term not in (10, 15, 20) or pay <= 0 or pay > term:
                why = "납입·보험기간 오류"
            elif age < 0 or age + term - 1 >= nl:
                why = "생명표 적용 연령 범위 밖"
            elif S <= 0 or P <= 0 or P > S:
                why = "금액 오류"
        if why:
            excluded.append((rid, why, pos))
        else:
            seen_id.add(rid); seen_no.add(key)
            accepted.append({"source_row_id": rid, "policy_no": str(r["policy_no"]).strip(), "sex": r["sex"], "age": age,
                             "term": term, "pay_term": pay, "sum_assured": S, "premium": P})
    return accepted, excluded


def validate(src, eng_cf, eng_bel, eng_agg, lt):
    qm, qf = lt["q_m"].tolist(), lt["q_f"].tolist()
    nl = len(qm)
    # 1) 입력 대사: 원천 행 = 정상 반영 + 사유별 제외
    accepted, excl_list = screen_inputs(src, nl)
    excluded = {rid: why for rid, why, _ in excl_list if rid is not None}
    flags = []   # (source_row_id, 단계, 연도, 항목, 산출모형 값, 독립 값, 차이)
    acc_ids = {r["source_row_id"] for r in accepted}
    calc_ids = set(eng_bel.index)
    for rid in sorted(calc_ids - acc_ids):
        flags.append((rid, "입력→계산", None, excluded.get(rid, "계산 대상 아님"), None, None, None))
    for rid in sorted(acc_ids - calc_ids):
        flags.append((rid, "입력→계산", None, "계산 누락", None, None, None))
    # 2) 계약별 독립 재계산과 연도별 대조
    ecf = {k: g for k, g in eng_cf.groupby("source_row_id")}
    ind_bel = {}
    for r in accepted:
        rid = r["source_row_id"]
        if rid not in calc_ids:
            continue
        tab = qm if r["sex"] == "M" else qf
        L, bel = 1.0, 0.0
        g = ecf[rid].sort_values("t").to_dict("list")
        if len(g["t"]) != int(r["term"]):          # 현금흐름이 보험기간만큼 있는지(만기 처리 오류)
            first = (rid, "계산", min(len(g["t"]), int(r["term"])), "보험기간", len(g["t"]), int(r["term"]), len(g["t"]) - int(r["term"]))
        else:
            first = None
        for t in range(int(r["term"])):
            q = tab[int(r["age"]) + t]
            dth = L * q; lap = (L - dth) * W[t]
            paying = t < r["pay_term"]
            prem = L * r["premium"] if paying else 0.0
            clm = dth * r["sum_assured"]
            expn = (L * BETA * r["premium"] if paying else 0.0) + (ALPHA * r["premium"] if t == 0 else 0.0)
            pv_t = clm * (1 + I) ** -(t + 1) + (expn - prem) * (1 + I) ** -t
            bel += pv_t
            if first is None and t < len(g["t"]):
                for name, mine, tol in (("사망률", q, TOL_RATE), ("해지건수", lap, TOL_RATE), ("유지계약", L, TOL_RATE),
                                        ("보험료", prem, TOL_AMT), ("보험금", clm, TOL_AMT),
                                        ("사업비", expn, TOL_AMT), ("현가순유출", pv_t, TOL_AMT)):
                    e = g[name][t]
                    if abs(e - mine) > tol:
                        first = (rid, "계산", t, name, e, mine, e - mine); break
            L = L - dth - lap
        ind_bel[rid] = bel
        if first:
            flags.append(first)
        elif abs(eng_bel[rid] - bel) > TOL_AMT:
            flags.append((rid, "계산", None, "BEL", eng_bel[rid], bel, eng_bel[rid] - bel))
    # 3) 집계 대사: 계약별 BEL 합계 = 연령대·보험기간별 집계 합계 (독립 BEL 기준)
    #    칸별 합계 차이가 (가) 그 칸 계약별 차이 절댓값의 합보다 크면 계약별 비교로 설명 불가 -> 집계 단계 오류(누락·중복·잘못된 칸·합산 오류)
    #                     (나) 그 이하지만 TOL_AGG 초과면 계약별 오차가 한쪽으로 쌓인 쏠림
    ind_df = pd.DataFrame(accepted, columns=ACC_COLS)   # 정상 반영 행이 0건이어도 멈추지 않도록 열을 고정
    ind_df["BEL"] = ind_df["source_row_id"].map(ind_bel)
    ind_df["eng"] = ind_df["source_row_id"].map(eng_bel)
    ind_df["adiff"] = (ind_df["eng"] - ind_df["BEL"]).abs()
    ind_df["band"] = (ind_df["age"] // 10) * 10
    ia = ind_df.groupby(["band", "term"])["BEL"].sum()
    abs_sum = ind_df.groupby(["band", "term"])["adiff"].sum()
    agg_diff = []
    m = eng_agg.set_index(["band", "term"])["BEL"]
    for k in sorted(set(ia.index) | set(m.index)):
        d = float(m.get(k, 0.0) - ia.get(k, 0.0)); bound = float(abs_sum.get(k, 0.0))
        if abs(d) > bound + 1e-6:        # 합산 부동소수점 오차 여유
            agg_diff.append({"band": k[0], "term": k[1], "차이": d, "계약별 차이 절댓값 합": bound, "유형": "집계 오류"})
        elif abs(d) > TOL_AGG:
            agg_diff.append({"band": k[0], "term": k[1], "차이": d, "계약별 차이 절댓값 합": bound, "유형": "쏠림"})
    summary = {"원천 행": len(src), "정상 반영": len(accepted), "제외": len(excl_list),
               "제외 사유": pd.Series([w for _, w, _ in excl_list], dtype=object).value_counts().to_dict(),
               "대사 일치(원천=정상+제외)": len(src) == len(accepted) + len(excl_list),
               "합계 BEL 산출모형": float(eng_bel.sum()), "합계 BEL 독립": float(sum(ind_bel.values())),
               "집계 불일치 셀": len(agg_diff), "집계 오류 셀": sum(a["유형"] == "집계 오류" for a in agg_diff),
               "쏠림 셀": sum(a["유형"] == "쏠림" for a in agg_diff),
               "계약별 차이 절댓값 합": float(ind_df["adiff"].sum()), "계약별 최대 차이": float(ind_df["adiff"].max()),
               "경고 계약 수": len({f[0] for f in flags})}
    fl = pd.DataFrame(flags, columns=["source_row_id", "단계", "연도", "항목", "산출모형", "독립", "차이"])
    return fl, summary, pd.DataFrame(agg_diff)


# ------------------------------------------------------------------ 오류 심기와 평가
def make_faulty(df, n_each, seed, lt):
    """정상 데이터와 분리된 시험 사본: 오류를 심고 정답표를 반환한다."""
    rng = np.random.default_rng(seed + 1)
    ids = df["source_row_id"].values
    short = df[df["pay_term"] < df["term"]]["source_row_id"].values       # 납입 종료 후 수납 시험 가능 계약
    pick = rng.choice(ids, n_each * 3, replace=False)
    pk = rng.choice(short, n_each, replace=False)
    pick = [x for x in pick if x not in set(pk)][: n_each * 2]
    faults, key = {}, []
    by = df.set_index("source_row_id")
    for r in pick[:n_each]:
        faults[int(r)] = ("q_shift", 0); key.append((int(r), "사망률 한 살 밀림", 0, "사망률"))
    for r in pick[n_each:n_each * 2]:
        y = int(rng.integers(1, by.loc[r, "term"] - 1))
        faults[int(r)] = ("lapse_omit", y); key.append((int(r), "해지 누락", y, "해지건수"))
    for r in pk:
        y = int(by.loc[r, "pay_term"])
        faults[int(r)] = ("prem_after_end", y); key.append((int(r), "납입 종료 후 수납", y, "보험료"))
    dup_src = rng.choice(ids, n_each, replace=False)
    dups = df[df["source_row_id"].isin(dup_src)].copy()
    dups["source_row_id"] = np.arange(ids.max() + 1, ids.max() + 1 + len(dups))
    for _, r in dups.iterrows():
        key.append((int(r["source_row_id"]), "동일 계약 중복", None, "계약번호 중복"))
    bad = pd.concat([df, dups], ignore_index=True)
    return bad, faults, pd.DataFrame(key, columns=["source_row_id", "오류", "발생 연도", "예상 탐지 항목"])


def evaluate(key, flags):
    f = flags.drop_duplicates("source_row_id").set_index("source_row_id")
    rows, missed = [], 0
    for r in key.itertuples():
        hit = r.source_row_id in f.index
        ok_item = hit and f.loc[r.source_row_id, "항목"] == r._4
        ok_year = hit and (pd.isna(r._3) or f.loc[r.source_row_id, "연도"] == r._3)
        rows.append({"source_row_id": r.source_row_id, "오류": r.오류, "탐지": bool(hit), "항목 일치": bool(ok_item), "연도 일치": bool(ok_year)})
        missed += (not hit)
    res = pd.DataFrame(rows)
    false_alarm = len(set(f.index) - set(key["source_row_id"]))
    return res, missed, false_alarm


# ------------------------------------------------------------------ Excel 표본 독립 재산출
def pick_sample(df):
    sel = []
    def first(mask, why):
        d = df[mask]
        if len(d) and int(d.iloc[0]["source_row_id"]) not in [s[0] for s in sel]:
            sel.append((int(d.iloc[0]["source_row_id"]), why))
    first(df["age"] == df["age"].min(), "최저 연령")
    first(df["age"] + df["term"] == (df["age"] + df["term"]).max(), "최고 도달연령(생명표 끝 쪽)")
    first((df["term"] == 10) & (df["pay_term"] == 10), "최단 전기납")
    first((df["term"] == 20) & (df["pay_term"] == 20), "최장 전기납")
    first((df["term"] == 20) & (df["pay_term"] == 5), "납입 종료 후 15년 유지")
    first((df["term"] == 15) & (df["pay_term"] == 10), "납입 종료 5년 후 만기")
    first((df["term"] == 10) & (df["pay_term"] == 5), "납입 종료 직후부터 5년 유지")
    first((df["term"] == 15) & (df["pay_term"] == 5), "납입 5년, 만기 15년")
    first((df["sex"] == "F") & (df["age"] == df[df["sex"] == "F"]["age"].max()), "여성 최고 연령")
    first((df["sex"] == "F") & (df["age"] == df[df["sex"] == "F"]["age"].min()), "여성 최저 연령")
    first(df["sum_assured"] == df["sum_assured"].max(), "최대 가입금액")
    first(df["sum_assured"] == df["sum_assured"].min(), "최소 가입금액")
    first((df["term"] == 20) & (df["pay_term"] == 19), "납입 종료 1년 전 만기 구조") if (df["pay_term"] == 19).any() else None
    return sel


def sample_excel(df, lt, eng_bel, path):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    sel = pick_sample(df)
    sdf = df.set_index("source_row_id").loc[[s[0] for s in sel]]
    wb = Workbook(); ws = wb.active; ws.title = "설명"
    for i, s in enumerate(["경계 사례 표본 독립 재산출 (3단계)", "산출모형(Python)과 별도로 같은 규칙을 Excel 수식으로 다시 계산한다.",
                           "계산 시트에는 Python 결과를 넣지 않았고, 대조 시트의 Python BEL만 값으로 붙였다.",
                           "규칙: 연초 보험료·유지비(β x 납입된 보험료)·초기비 α x P(첫해), 연말 사망보험금, 사망 후 해지(경과연도별 해지율, 가정 시트), 할인 3%.",
                           "BEL = PV보험금 + PV사업비 - PV보험료. 보험료 P는 계약별 고정 입력."], 1):
        ws.cell(i, 1, s)
    wp = wb.create_sheet("가정")
    for r, (k, v) in enumerate([("할인율", I), ("유지비율 β", BETA), ("초기비 계수 α", ALPHA), ("해지율(1년차)", float(W[0]))], 1):
        wp.cell(r, 1, k); wp.cell(r, 2, v)
    wp.cell(1, 4, "경과연도"); wp.cell(1, 5, "해지율")
    for t in range(MAXT):
        wp.cell(t + 2, 4, t); wp.cell(t + 2, 5, float(W[t]))
    wl = wb.create_sheet("생명표"); wl.append(["연령", "사망확률(남)", "사망확률(여)"])
    for a, m, f in zip(lt["age"], lt["q_m"], lt["q_f"]):
        wl.append([int(a), float(m), float(f)])
    LT = f"'생명표'!$A$2:$C${len(lt) + 1}"
    wc = wb.create_sheet("표본계약")
    wc.append(["source_row_id", "경계 사유", "성별", "가입연령", "보험기간", "납입기간", "보험금", "보험료 P"])
    for rid, why in sel:
        r = sdf.loc[rid]
        wc.append([rid, why, r["sex"], int(r["age"]), int(r["term"]), int(r["pay_term"]), int(r["sum_assured"]), float(r["premium"])])
    nc = len(sel)
    cf = wb.create_sheet("현금흐름")
    cf.append(["source_row_id", "경과연도", "연령", "사망률", "연초유지", "사망", "해지", "보험료", "유지비", "초기비", "보험금", "현가 순유출"])
    r0 = 2; row = r0
    for k, (rid, _) in enumerate(sel):
        cr = k + 2
        for t in range(int(sdf.loc[rid, "term"])):
            L = f"E{row}"
            cf.append([
                rid, t, f"='표본계약'!$D${cr}+B{row}",
                f"=IF('표본계약'!$C${cr}=\"M\",VLOOKUP(C{row},{LT},2,FALSE),VLOOKUP(C{row},{LT},3,FALSE))",
                1 if t == 0 else f"=E{row - 1}-F{row - 1}-G{row - 1}",
                f"={L}*D{row}", f"=({L}-F{row})*VLOOKUP(B{row},'가정'!$D$2:$E$21,2,FALSE)",
                f"=IF(B{row}<'표본계약'!$F${cr},{L}*'표본계약'!$H${cr},0)",
                f"=IF(B{row}<'표본계약'!$F${cr},{L}*'가정'!$B$2*'표본계약'!$H${cr},0)",
                f"=IF(B{row}=0,'가정'!$B$3*'표본계약'!$H${cr},0)",
                f"=F{row}*'표본계약'!$G${cr}",
                f"=K{row}*(1+'가정'!$B$1)^-(B{row}+1)+(I{row}+J{row}-H{row})*(1+'가정'!$B$1)^-B{row}"])
            row += 1
    last = row - 1
    wd = wb.create_sheet("대조")
    wd.append(["source_row_id", "경계 사유", "Excel BEL", "Python BEL", "차이(원)", "판정"])
    for k, (rid, why) in enumerate(sel):
        r = k + 2
        wd.append([rid, why, f"=SUMIF('현금흐름'!$A$2:$A${last},A{r},'현금흐름'!$L$2:$L${last})", float(eng_bel[rid]),
                   f"=C{r}-D{r}", f'=IF(ABS(E{r})<=1,"일치","불일치")'])
    wd.cell(nc + 3, 1, "최대 절대 차이(원)"); wd.cell(nc + 3, 3, f"=MAX(MAX(E2:E{nc + 1}),-MIN(E2:E{nc + 1}))")
    wd.cell(nc + 4, 1, "불일치 건수"); wd.cell(nc + 4, 3, f'=COUNTIF(F2:F{nc + 1},"불일치")')
    for sh in wb.worksheets:
        for c in sh[1]:
            c.font = Font(bold=True)
    wb.save(path)
    return nc, nc + 3


def excel_result(df, lt, eng_bel, path):
    sys.path.insert(0, str(Path(__file__).parent))
    import build_excel
    nc, mrow = sample_excel(df, lt, eng_bel, path)
    build_excel.recalc(path)
    from openpyxl import load_workbook
    wd = load_workbook(path, data_only=True)["대조"]
    return nc, wd.cell(mrow, 3).value, wd.cell(mrow + 1, 3).value


# ------------------------------------------------------------------ 실행
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, nargs="+", default=[100, 10000])
    ap.add_argument("--seed", type=int, default=20261215)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    lt = load_lt(); ok = True; rows = []
    for n in a.n:
        t0 = time.time()
        df, meta = generate(n, a.seed, lt)
        df.to_csv(OUT / f"contracts_{n}.csv", index=False, encoding="utf-8-sig")
        json.dump({**meta, "alpha": ALPHA, "할인율": I, "β": BETA, "해지율": [float(x) for x in W], "생성 스크립트": "verification/bulk_validation.py"},
                  open(OUT / f"generation_{n}.json", "w"), ensure_ascii=False, indent=1)
        # (가) 정상 데이터: 경고가 없어야 한다
        cf, bel = engine(df, lt)
        cf.to_csv(OUT / f"cashflow_{n}.csv", index=False)
        fl, sm, ad = validate(df, cf, bel, aggregate(df, bel), lt)
        clean_flags = len(fl)
        # (나) 오류 시험 사본: 정답표를 먼저 저장하고, 검증 프로그램에는 넘기지 않는다
        n_each = max(1, n // 1000) if n >= 1000 else 1
        n_each = 10 if n >= 10000 else n_each
        bad, faults, key = make_faulty(df, n_each, a.seed, lt)
        key.to_csv(OUT / f"answer_key_{n}.csv", index=False, encoding="utf-8-sig")
        bcf, bbel = engine(bad, lt, faults)
        bfl, bsm, bad_agg = validate(bad, bcf, bbel, aggregate(bad, bbel), lt)
        bfl.to_csv(OUT / f"detections_{n}.csv", index=False, encoding="utf-8-sig")
        res, missed, false_alarm = evaluate(pd.read_csv(OUT / f"answer_key_{n}.csv", encoding="utf-8-sig"), bfl)
        res.to_csv(OUT / f"evaluation_{n}.csv", index=False, encoding="utf-8-sig")
        # (다) 경계 사례 표본을 Excel로 독립 재산출
        nx, xmax, xbad = excel_result(df, lt, bel, OUT / f"excel_sample_{n}.xlsx")
        by = res.groupby("오류").agg(심은수=("탐지", "size"), 탐지=("탐지", "sum"), 항목일치=("항목 일치", "sum"), 연도일치=("연도 일치", "sum"))
        passed = (clean_flags == 0 and sm["대사 일치(원천=정상+제외)"] and sm["집계 불일치 셀"] == 0 and missed == 0
                  and false_alarm == 0 and res["항목 일치"].all() and res["연도 일치"].all() and bsm["집계 불일치 셀"] > 0
                  and xbad == 0 and xmax <= TOL_AMT)
        ok &= bool(passed)
        print(f"\n=== 계약 {n:,}건 ({time.time() - t0:.1f}초) ===")
        print(f"정상 데이터: 경고 {clean_flags}건, 원천 {sm['원천 행']}=정상 {sm['정상 반영']}+제외 {sm['제외']}, 집계 불일치 {sm['집계 불일치 셀']}, "
              f"합계 BEL 산출 {sm['합계 BEL 산출모형']:,.2f} / 독립 {sm['합계 BEL 독립']:,.2f}")
        print(f"오류 시험: 심은 오류 {len(key)}건, 탐지 {int(res['탐지'].sum())}, 누락 {missed}, 정상인데 경고 {false_alarm}, "
              f"항목 일치 {int(res['항목 일치'].sum())}, 연도 일치 {int(res['연도 일치'].sum())}, 집계 불일치 셀 {bsm['집계 불일치 셀']}")
        print(by.to_string())
        print(f"Excel 표본 {nx}건: 최대 절대 차이 {xmax:.3g}원, 불일치 {xbad}건")
        rows.append({"계약 수": n, "시드": a.seed, "정상 데이터 경고": clean_flags, "심은 오류": len(key), "탐지": int(res["탐지"].sum()),
                     "누락": missed, "정상인데 경고": false_alarm, "항목 일치": int(res["항목 일치"].sum()), "연도 일치": int(res["연도 일치"].sum()),
                     "Excel 표본 수": nx, "Excel 최대 차이(원)": xmax, "Excel 불일치": xbad, "판정": "통과" if passed else "실패"})
    pd.DataFrame(rows).to_csv(OUT / "step3_summary.csv", index=False, encoding="utf-8-sig")
    print("\n3단계 판정:", "통과" if ok else "실패")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
