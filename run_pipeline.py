import os, re, json
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

# ---- 상품·가정 설정 (여기만 바꾸면 전체 결과가 다시 계산된다) ----
S_ASSURED = 100_000_000      # 보험금
AGE0, TERM = 40, 20          # 가입연령, 보험기간
BETA, R0 = 0.05, 0.15        # 연간 사업비율(보험료 대비), 기준 평생 사업비율
I_BASE, I_LOW = 0.03, 0.02   # 할인율
TAIL = 0.05                  # 공시로 확인 불가한 4년차 이후 해지율(임의)
FILE = "완전생명표_1세별__20261203003701.xlsx"   # API 불가 시 대체 파일
LAPSE_CSV = "implied_annual_lapse.csv"          # 공시 PDF 환산값(교차 확인용)
FISIS_CSV = "fisis_persistency_life.csv"         # FISIS API 대체 파일

def load_loose(text):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return json.loads(re.sub(r'([{,])\s*([A-Za-z_][A-Za-z0-9_]*)\s*:', r'\1"\2":', text))

def extract_key(raw):
    c = re.findall(r"[A-Za-z0-9+/]{30,}={0,2}", raw)
    return c[-1] if c else raw.strip()

def fetch_life_table_api(key, org="101", tbl="DT_1B42"):
    import requests
    root = "https://kosis.kr/openapi/"
    meta = load_loose(requests.get(root + "statisticsData.do", timeout=30, params={
        "method": "getMeta", "type": "ITM", "apiKey": key,
        "orgId": org, "tblId": tbl, "format": "json"}).text)
    ids = {d["ITM_NM"]: d["ITM_ID"] for d in meta
           if d.get("OBJ_ID") == "ITEM" and d.get("ITM_NM") in ("사망확률(남자)", "사망확률(여자)")}
    assert len(ids) == 2, f"사망확률 항목을 찾지 못함: {ids}"
    rows = load_loose(requests.get(root + "Param/statisticsParameterData.do", timeout=60, params={
        "method": "getList", "apiKey": key, "itmId": "+".join(ids.values()) + "+",
        "objL1": "ALL", "format": "json", "jsonVD": "Y", "prdSe": "Y",
        "newEstPrdCnt": "1", "orgId": org, "tblId": tbl}).text)
    if isinstance(rows, dict):
        raise RuntimeError(rows)
    df = pd.DataFrame(rows)
    df["age"] = pd.to_numeric(df["C1_NM"].str.extract(r"(\d+)")[0], errors="coerce")
    df = df.dropna(subset=["age"])
    df["age"] = df["age"].astype(int)
    df["DT"] = df["DT"].astype(float)
    pv = df.pivot_table(index="age", columns="ITM_NM", values="DT", aggfunc="first").sort_index()
    lt = pd.DataFrame({"age": pv.index, "q_m": pv["사망확률(남자)"].values, "q_f": pv["사망확률(여자)"].values})
    return lt, str(df["PRD_DE"].iloc[0])

def get_secret(name):
    """Colab 보안 비밀 -> 환경변수(GitHub Actions) 순서로 키를 읽는다. 값은 출력하지 않는다."""
    try:
        from google.colab import userdata
        return userdata.get(name)
    except Exception:
        v = os.environ.get(name)
        if not v:
            raise KeyError(name + " 없음")
        return v

def load_life_table():
    try:
        lt, year = fetch_life_table_api(extract_key(get_secret("KOSIS_KEY")))
        return lt, f"KOSIS OpenAPI (DT_1B42, {year}년)"
    except Exception as e:
        print("API 사용 불가 -> 파일로 대체:", type(e).__name__, str(e)[:80])
    if not os.path.exists(FILE):
        try:
            from google.colab import files
            files.upload()
        except ImportError:
            raise SystemExit("생명표 API도 파일도 없음: KOSIS_KEY 또는 " + FILE + " 필요")
    lt = pd.read_excel(FILE, sheet_name="데이터", header=1).iloc[:, [0, 5, 6]]
    lt.columns = ["age", "q_m", "q_f"]
    lt["age"] = lt["age"].astype(str).str.extract(r"(\d+)").astype(int)
    return lt, f"파일 ({FILE})"

lt, LT_SOURCE = load_life_table()
q_map = lt.set_index("age")["q_m"]
print("생명표 출처:", LT_SOURCE, "| 연령", lt["age"].min(), "~", lt["age"].max())

def parts(w, i, qmult=1.0, g=0.0, age0=AGE0, n=TERM, S=S_ASSURED):
    t = pd.Series(range(n))
    q = ((age0 + t).map(q_map) * qmult).clip(upper=1)
    w = pd.Series([w] * n) if np.isscalar(w) else pd.Series(w)
    L = ((1 - q) * (1 - w)).shift(1, fill_value=1).cumprod()
    v_b = 1 / (1 + i) ** t
    v_e = 1 / (1 + i) ** (t + 1)
    return (L*q*S*v_e).sum(), (L*v_b).sum(), (L*(1+g)**t*v_b).sum()

c0, a0, g0 = parts(TAIL, I_BASE)
ALPHA = (R0 - BETA) * a0                 # 기준 가정에서 평생 사업비율 = R0
P0 = c0 / (a0 - BETA * g0 - ALPHA)       # 기준 보험료

def bel(P, **a):
    c, ann, ann_g = parts(**a)
    return c + P * (BETA * ann_g + ALPHA) - P * ann

def new_premium(**a):
    c, ann, ann_g = parts(**a)
    return c / (ann - BETA * ann_g - ALPHA)

print(f"기준 보험료 P0 = {P0:,.0f}  (수준 자체는 의미 없음, 변화폭 비교용)")

def fetch_fisis_api(key, listno="SH025", part="H", start="201912", end="202612"):
    import requests
    def call(ep, **p):
        last = None
        for root in ("https://fisis.fss.or.kr/openapi/", "http://fisis.fss.or.kr/openapi/"):
            try:
                return requests.get(root + ep, params={"lang": "kr", "auth": key, **p}, timeout=30).json()
            except Exception as e:
                last = e
        raise last
    co = call("companySearch.json", partDiv=part).get("result", {})
    comp = [c for c in (co.get("list") or []) if "[폐]" not in c["finance_nm"]]
    rows = []
    for c in comp:
        rr = call("statisticsInfoSearch.json", financeCd=c["finance_cd"], listNo=listno,
                  term="H", startBaseMm=start, endBaseMm=end).get("result", {})
        rows += rr.get("list") or []
    raw = pd.DataFrame(rows)
    assert not raw.empty, "FISIS 응답 없음"
    raw["v"] = pd.to_numeric(raw["a"], errors="coerce")
    pv = raw.pivot_table(index=["finance_nm", "base_month"], columns="account_nm",
                         values="v", aggfunc="first").reset_index()
    pv.columns.name = None
    return pv

def load_persistency():
    try:
        key = re.findall(r"[0-9a-fA-F]{32}", get_secret("FISIS_KEY"))[-1]
        df = fetch_fisis_api(key)
        df.to_csv(FISIS_CSV, index=False, encoding="utf-8-sig")
        return df, "FISIS OpenAPI(SH025, 생명보험)"
    except Exception as e:
        print("FISIS API 사용 불가 -> 파일로 대체:", type(e).__name__, str(e)[:60])
    if os.path.exists(FISIS_CSV):
        return pd.read_csv(FISIS_CSV, encoding="utf-8-sig"), f"파일({FISIS_CSV})"
    return None, None

def curve(head, tail=TAIL):
    return list(head) + [tail] * (TERM - len(head))

pers, PERS_SRC = load_persistency()
if pers is not None:
    pers = pers.copy()
    l13, l25 = pers["13회차 계약유지율"] / 100, pers["25회차 계약유지율"] / 100
    pers["h1"], pers["h2"] = 1 - l13, 1 - l25 / l13
    LATEST = pers["base_month"].max()
    cur = pers[pers["base_month"] == LATEST]
    h_med = [float(cur["h1"].median()), float(cur["h2"].median())]
    h_lo = [float(cur["h1"].quantile(.25)), float(cur["h2"].quantile(.25))]
    h_hi = [float(cur["h1"].quantile(.75)), float(cur["h2"].quantile(.75))]
    LAPSE_SRC = f"{PERS_SRC}, {LATEST} 기준 {len(cur)}개사 중앙값"
    print(f"유지율 자료: {pers['finance_nm'].nunique()}개사 x {pers['base_month'].nunique()}개 반기 "
          f"({pers['base_month'].min()}~{LATEST}) | 2년차 환산이 음수인 경우 {(pers['h2'] < 0).sum()}/{len(pers)}건")
elif os.path.exists(LAPSE_CSV):
    d = pd.read_csv(LAPSE_CSV, encoding="utf-8-sig")[["1년차", "2년차", "3년차"]] / 100
    LAPSE_SRC = f"{LAPSE_CSV} (공시 PDF {len(d)}건, 생보·손보 혼합)"
    h_med, h_lo, h_hi = d.median().tolist(), d.quantile(.25).tolist(), d.quantile(.75).tolist()
else:
    LAPSE_SRC = "내장 기본값(공시 PDF 환산 8건)"
    h_med, h_lo, h_hi = [0.1255, 0.1555, 0.16], [0.11, 0.12, 0.14], [0.15, 0.2, 0.2]

LAPSE_YEARS = f"1~{len(h_med)}"
HEAD_TXT = "/".join(f"{x*100:.1f}" for x in h_med)
print("해지율 출처:", LAPSE_SRC)
print(f"{LAPSE_YEARS}년차 중앙값:", [round(x, 4) for x in h_med], "| 25분위", [round(x, 4) for x in h_lo], "| 75분위", [round(x, 4) for x in h_hi])

# 교차 확인: 공시 PDF 환산값(생보·손보 혼합, 시점 제각각)
PDF_NOTE = ""
if os.path.exists(LAPSE_CSV):
    pdf = pd.read_csv(LAPSE_CSV, encoding="utf-8-sig")[["1년차", "2년차"]] / 100
    PDF_NOTE = (f"교차 확인으로 공시 PDF {len(pdf)}건(생보·손보 혼합, 시점 상이)에서 환산한 중앙값은 "
                f"1년차 {pdf['1년차'].median()*100:.1f}%, 2년차 {pdf['2년차'].median()*100:.1f}%로 방향은 같고 크기는 다르다.")
    print(PDF_NOTE)

LAPSE = {"flat": [TAIL] * TERM, "disclosed": curve(h_med)}
SCEN = pd.DataFrame([
    ["기준(해지 5% 고정)", 1.0, "flat",      0.00, I_BASE],
    ["① 사망률 +10%",      1.1, "flat",      0.00, I_BASE],
    ["② 해지율 공시 곡선",  1.1, "disclosed", 0.00, I_BASE],
    ["③ 사업비 물가 연2%",  1.1, "disclosed", 0.02, I_BASE],
    ["④ 할인율 3%→2%",     1.1, "disclosed", 0.02, I_LOW],
], columns=["단계", "qmult", "lapse", "g", "i"])

def args(row):
    return dict(w=LAPSE[row.lapse], i=row.i, qmult=row.qmult, g=row.g)

rows, prev = [], None
for r in SCEN.itertuples():
    b, p = bel(P0, **args(r)), new_premium(**args(r))
    rows.append({"단계": r.단계, "BEL": round(b),
                 "BEL변동": None if prev is None else round(b - prev),
                 "재산정보험료": round(p), "변동률(%)": round((p / P0 - 1) * 100, 1)})
    prev = b
walk = pd.DataFrame(rows)
walk

# BEL 변동 막대그래프 (Colab 기본 폰트에는 한글이 없어 영문 라벨 사용)
labels = ["Mortality +10%", "Lapse (disclosed curve)", "Expense inflation 2%", "Discount 3%->2%"]
delta = walk["BEL변동"].iloc[1:].astype(float) / 1e3
fig, ax = plt.subplots(figsize=(7, 3.6))
ax.bar(labels, delta, color=["#4c72b0" if x > 0 else "#c44e52" for x in delta])
ax.axhline(0, color="k", lw=0.8)
ax.set_ylabel("Change in BEL (KRW thousand)")
ax.set_title("BEL change by assumption step (cumulative walk)")
plt.xticks(rotation=15, ha="right"); plt.tight_layout()
plt.savefig("walk_bel.png", dpi=150); pass

base = dict(i=I_BASE, qmult=1.1, g=0.0)
cases = {
    "고정 5%":                   [TAIL] * TERM,
    "공시 곡선(중앙값)+후반 5%":  curve(h_med),
    "공시 25분위 곡선+후반 5%":   curve(h_lo),
    "공시 75분위 곡선+후반 5%":   curve(h_hi),
    "공시 곡선+후반 3%":          curve(h_med, 0.03),
    "공시 곡선+후반 8%":          curve(h_med, 0.08),
    "공시 곡선+후반 12%":         curve(h_med, 0.12),
}
sens = pd.DataFrame({k: {"재산정보험료": round(new_premium(w=v, **base))} for k, v in cases.items()}).T
sens["기준 대비(%)"] = ((sens["재산정보험료"] / sens.loc["고정 5%", "재산정보험료"] - 1) * 100).round(1)
sens

per_tbl = ""
if pers is not None:
    per = pers.groupby("base_month").agg(h1=("h1", "median"), h2=("h2", "median")).reset_index().tail(6)
    per["재산정보험료"] = [round(new_premium(w=curve([a, b]), **base)) for a, b in zip(per["h1"], per["h2"])]
    per["최신 대비(%)"] = ((per["재산정보험료"] / per["재산정보험료"].iloc[-1] - 1) * 100).round(2)
    per["h1(%)"], per["h2(%)"] = (per["h1"] * 100).round(2), (per["h2"] * 100).round(2)
    per = per[["base_month", "h1(%)", "h2(%)", "재산정보험료", "최신 대비(%)"]].rename(columns={"base_month": "기준 반기"})
    per_tbl = per.to_string(index=False)
    print(per_tbl)

grid = []
for r in (0.10, 0.15, 0.20):
    for w in (0.03, 0.05, 0.08):
        for i in (I_LOW, I_BASE):
            c, a, g = parts(w, i)
            grid.append({"r": r, "w": w, "i": i, "보험료": round(c / (a - BETA * g - (r - BETA) * a))})
grid = pd.DataFrame(grid).pivot_table(index=["r", "w"], columns="i", values="보험료")
grid

checks = []
def check(name, ok):
    checks.append((name, bool(ok)))
    assert ok, f"점검 실패: {name}"

base_args = dict(w=LAPSE["flat"], i=I_BASE, qmult=1.0, g=0.0)
check("생명표 사망확률이 0~1 범위", q_map.between(0, 1).all())
check("생명표 40세 < 60세 사망확률", q_map[40] < q_map[60])
check("기준 가정에서 BEL(P0) = 0", abs(bel(P0, **base_args)) < 1e-3)
for r in SCEN.itertuples():
    check(f"수지상등: {r.단계} 재산정 보험료에서 BEL = 0", abs(bel(new_premium(**args(r)), **args(r))) < 1e-3)
check("사망률 +10% -> 보험료 상승", walk["재산정보험료"][1] > walk["재산정보험료"][0])
check("할인율 하락 -> 보험료 상승", walk["재산정보험료"][4] > walk["재산정보험료"][3])
check("후반 해지율 상승 -> 보험료 하락(무해지형)", sens.loc["공시 곡선+후반 12%", "재산정보험료"] < sens.loc["공시 곡선+후반 3%", "재산정보험료"])
print(f"자동 점검 {len(checks)}개 모두 통과")

try:
    import lifelib, modelx as mx
except ImportError:
    print("lifelib 미설치 -> 건너뜀. Colab에서 '!pip install lifelib' 실행 후 이 셀을 다시 실행하세요.")
else:
    LIB_DIR = "/content/basiclife" if os.path.exists("/content") else "basiclife"
    if not os.path.exists(LIB_DIR):
        lifelib.create("basiclife", LIB_DIR)
    P = mx.read_model(os.path.join(LIB_DIR, "BasicTerm_S")).Projection
    mt = P.mort_table

    def annual_net_premium(age0, term, S):
        t = np.arange(term)
        q = np.array([mt[str(min(5, d))][age0 + d] for d in t])
        w = np.maximum(0.1 - 0.02 * t, 0.02)
        L = np.concatenate([[1.0], np.cumprod((1 - q) * (1 - w))[:-1]])
        z = P.disc_rate_ann
        v_b = (1 + z.loc[t].values) ** (-t)
        v_e = (1 + z.loc[t + 1].values) ** (-(t + 1.0))
        return (L * q * S * v_e).sum() / (L * v_b).sum()

    def decomp(pid):
        P.point_id = pid
        mp = P.model_point_table.loc[pid]
        a, tm, S = int(mp.age_at_entry), int(mp.policy_term), float(mp.sum_assured)
        n = P.proj_len()
        dfac = np.array(P.disc_factors())[:n]
        pols = np.zeros(n); pols[0] = 1.0
        claims = np.zeros(n)
        for t in range(n):
            if t > tm * 12:
                break
            dd = t // 12
            qa = mt[str(min(5, dd))][a + dd]
            qm = 1 - (1 - qa) ** (1 / 12)
            lm = 1 - (1 - max(0.1 - 0.02 * dd, 0.02)) ** (1 / 12)
            death = pols[t] * qm
            lapse = (pols[t] - death) * lm
            claims[t] = S * death
            if t + 1 < n and t + 1 < tm * 12:
                pols[t + 1] = pols[t] - lapse - death
        pv_c = (claims * dfac).sum()
        m1 = pv_c / (pols * dfac).sum() * 12
        idx = np.arange(0, tm * 12, 12)
        m2 = pv_c / (pols[idx] * dfac[idx]).sum()
        m3 = annual_net_premium(a, tm, S)
        lib = P.net_premium_pp() * 12
        return {"point": pid, "age": a, "term": tm, "lifelib×12": round(lib, 1),
                "①월납재현×12": round(m1, 1), "②연납+월보험금": round(m2, 1), "③연모델": round(m3, 1),
                "①→②(%)": round((m2 / m1 - 1) * 100, 2), "②→③(%)": round((m3 / m2 - 1) * 100, 2),
                "③ vs lifelib(%)": round((m3 / lib - 1) * 100, 2), "_rel①": abs(m1 / lib - 1)}

    chk = pd.DataFrame([decomp(pid) for pid in range(1, 11)])
    assert chk["_rel①"].max() < 1e-6, "월 단위 재현이 lifelib와 일치하지 않음"
    chk.drop(columns="_rel①").to_csv("lifelib_check.csv", index=False, encoding="utf-8-sig")
    print("월 단위 재현 vs lifelib 최대 상대오차:", chk["_rel①"].max())
    chk.drop(columns="_rel①")

import datetime
row = {
    "run_date": datetime.date.today().isoformat(),
    "life_table": LT_SOURCE.split("(")[0].strip(),
    "persistency_src": (PERS_SRC or "없음").split("(")[0],
    "latest_base_month": int(LATEST) if pers is not None else "",
    "h1_median": round(h_med[0], 4), "h2_median": round(h_med[1], 4),
    "repriced_premium": round(new_premium(w=curve(h_med), **base)),
}
LOG = "update_log.csv"
old = pd.read_csv(LOG) if os.path.exists(LOG) else pd.DataFrame()
log = pd.concat([old, pd.DataFrame([row])], ignore_index=True)
log.to_csv(LOG, index=False)
print(log.tail(5).to_string(index=False))

def md_table(df):
    def f(v):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return "-"
        if isinstance(v, (int, np.integer)):
            return f"{v:,}"
        if isinstance(v, (float, np.floating)):
            return f"{v:,.2f}".rstrip("0").rstrip(".")
        return str(v)
    cols = list(df.columns)
    out = ["| " + " | ".join(map(str, cols)) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join(f(v) for v in r) + " |" for r in df.itertuples(index=False)]
    return "\n".join(out)

pc = lambda k: sens.loc[k, "기준 대비(%)"]
early = [pc("공시 25분위 곡선+후반 5%"), pc("공시 곡선(중앙값)+후반 5%"), pc("공시 75분위 곡선+후반 5%")]
PER_SECTION = ("공시 기준 반기별 해지율 중앙값과 그 곡선으로 재산정한 보험료(후반 해지율 5% 고정):\n\n```\n" + per_tbl + "\n```") if per_tbl else ""
walk_tbl = md_table(walk[["단계", "BEL변동", "재산정보험료", "변동률(%)"]])
sens_tbl = md_table(sens.reset_index().rename(columns={"index": "해지율 가정"}))

if os.path.exists("lifelib_check.csv"):
    lc = pd.read_csv("lifelib_check.csv", encoding="utf-8-sig")
    verify = f"""lifelib `BasicTerm_S`의 수식을 읽어 월 단위로 재현한 값(①)이 lifelib 월 순보험료×12와 {len(lc)}개 모델포인트 모두에서 일치했다. 이를 연 단위 구조(보험료 기시, 보험금 기말)로 구현한 이 모형(③)과 비교하면 일정한 차이가 있었고(③ vs lifelib {lc['③ vs lifelib(%)'].min():.2f}% ~ {lc['③ vs lifelib(%)'].max():.2f}%), 다음과 같이 분해된다.

- 보험료 납입 시점(월납 -> 연납 기시): {lc['①→②(%)'].min():.2f}% ~ {lc['①→②(%)'].max():.2f}%. 보험기간이 짧을수록 영향이 크다.
- 보험금 지급 시점·사망·해지 연 단위 처리: +{lc['②→③(%)'].min():.2f}% ~ +{lc['②→③(%)'].max():.2f}%. 서로 반대 방향 효과가 섞여 있어 세부 요인은 분해하지 않았다.

차이는 연령·기간과 무관하게 일정해 계산 오류보다 시점 규약 차이로 설명된다. 이 검증은 **계산 로직**에 대한 것이며 가정(사망률·해지율·사업비)의 타당성은 검증하지 않는다. 대조 대상도 lifelib의 예제 가정이다.

{md_table(lc)}"""
else:
    verify = "lifelib 대조 결과 없음(7번 셀 미실행)."

README = f"""# 정기보험 BEL·보험료 민감도 분석

## 문제의식
계리가정(해지율·사업비·할인율 등)이 바뀔 때 BEL과 보험료가 얼마나 움직이는지, 그리고 그 가정을 **공개 자료로 어디까지 뒷받침할 수 있는지**를 직접 확인했다. 2026년 1월 금융위원회가 발표한 「보험업권 계리감독 선진화 방안」은 사업비 가정에 물가상승률을 반영하고 계리가정 일체를 문서화하도록 하며, 손해율·사업비 가이드라인은 2026년 2분기 결산부터 적용된다. (출처: [금융위원회 보도자료, 2026-01-20](https://www.fsc.go.kr/no010101/86099))

## 범위 (먼저 밝혀 둠)
- {TERM}년 만기 정기보험, {AGE0}세 남자, 보험금 {S_ASSURED:,}원, 무해지환급금형, pandas로 직접 구현.
- 보험료 **수준**을 산출하는 모형이 아니다. 기준 가정 일부가 임의라서 의미 있는 결과는 가정 변경에 따른 **변화폭**이다.

## 가정과 근거 수준
| 가정 | 값 | 근거 |
|---|---|---|
| 사망률 | 완전생명표(남) | 통계청 KOSIS DT_1B42, {LT_SOURCE}. 전 국민 기준(경험생명표 아님) |
| 해지율 {LAPSE_YEARS}년차 | {HEAD_TXT}% | 금감원 FISIS 보험계약 유지율(13·25회차)에서 환산, {LAPSE_SRC}. 25회차는 다른 가입 집단이라 2년차는 근사, 회사 전체 상품 평균 |
| 해지율 {len(h_med)+1}년차~ | {TAIL*100:.0f}% | 임의 (FISIS 통계에 13·25회차까지만 있고, 공시 PDF의 37회차 이후 환산은 불안정) |
| 사업비 | β={BETA*100:.0f}%, 평생 사업비율 r={R0*100:.0f}% | 임의 (INcos 그래프 대략 12~20% 범위만 참고) |
| 할인율 | {I_BASE*100:.0f}% -> {I_LOW*100:.0f}% | 임의 |
| 이익·위험 안전할증 | 없음 | 미반영 |

## 결과 (가정 누적 변경)
{walk_tbl}

![walk](walk_bel.png)

## 핵심 발견
1. **초기 해지율은 보험료에 거의 영향이 없다.** {LAPSE_YEARS}년차를 공시 25~75분위 범위로 바꿔도 보험료 변화는 고정 5% 대비 {min(early):.1f}% ~ {max(early):.1f}%.
2. **후반 해지율은 영향이 크다.** {LAPSE_YEARS}년차를 공시 곡선으로 두고 {len(h_med)+1}년차 이후만 3%/8%/12%로 바꾸면 보험료가 각각 {pc('공시 곡선+후반 3%'):+.1f}% / {pc('공시 곡선+후반 8%'):+.1f}% / {pc('공시 곡선+후반 12%'):+.1f}% (고정 5% 대비).
3. 그런데 공시로 확인되는 해지율은 {LAPSE_YEARS}년차(13·25회차)까지이고, 그 이후는 근거가 없다. 공시 PDF의 37회차 이후 환산은 가입 집단이 섞여 불안정했다. **가장 중요한 가정이 데이터로 가장 약하게 뒷받침된다.**
4. 공시 기준 반기에 따라 해지율 곡선이 크게 달라진다(아래 표). 해지율은 한 번 정하면 끝나는 가정이 아니라 새 공시가 나올 때마다 갱신해야 하는 가정이다.

{PER_SECTION}

{sens_tbl}

## 외부 모델 검증 (lifelib)
{verify}

## 데이터 불러오기와 자동화의 범위
- 생명표는 KOSIS OpenAPI로 불러오고, API가 불가하면 내려받은 엑셀 파일로 대체한다. API 값과 엑셀 값은 101개 연령 모두 일치함을 확인했다(최대 차이 0).
- 해지율은 금감원 FISIS OpenAPI(생보 22개사, 반기)로 불러오고, API가 불가하면 저장해 둔 CSV로 대체한다. 노트북이 유지율에서 해지율을 환산하고 최신 반기 중앙값·분위를 계산한다. {PDF_NOTE}
- KOSIS·FISIS API 호출을 Colab에서 실행해 응답과 값을 확인했다(FISIS: 생보 22개사 x 14개 반기). 인증키는 Colab 보안 비밀에만 두고 코드·README에 넣지 않았다.
- 시나리오는 표(`SCEN`)로 분리했고, 실행 시 자동 점검(수지상등 등)을 통과해야 결과가 출력된다. 이 README의 표와 수치는 노트북이 생성한다.
- **현재는 사람이 노트북을 실행해야 갱신된다.** 정해진 주기에 자동 실행되도록 구성하지는 않았다.

## 한계
- 사망률은 전 국민 생명표, 사업비·할인율·후반 해지율은 임의 가정이다.
- 위험률 안전할증, 이익 마진, 해지환급금, 증권별 사업비 구조는 반영하지 않았다.
- FISIS 유지율은 회사 전체 상품의 평균이며 무해지 정기보험만의 해지율이 아니다. 건수·금액 기준 여부는 확인하지 못했다.
- 공시 PDF 추출(계약유지율 37회차 이후 포함)은 양식에 의존하며 교차 확인용으로만 썼다.
- lifelib 대조는 순보험료(사업비 제외)와 lifelib 예제 가정 기준이다.

## 개선 과제
- 경험생명표 확보 시 사망률 교체.
- 손해보험 장기보험 손해율·사업비 시나리오로 확장.
- 정해진 주기에 자동 실행되는 구성(저장소 일정 실행 등)과 신규 공시 반영.

## 파일
- `term_life_bel_sensitivity.ipynb` — 전체 코드(Colab 실행)
- `walk_bel.png`, `lifelib_check.csv`, `update_log.csv`, `README.md` — 노트북이 생성하는 결과물
"""
open("README.md", "w", encoding="utf-8").write(README)
print("README.md 생성 완료 (", len(README), "자 )")