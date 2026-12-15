"""한계 보완 시험: 앞선 시험에서 다루지 않은 경우를 확인한다.

  python verification/limit_tests.py

T1 입력 오류 7종: 필수값 누락, 납입기간 오류, 보험기간 비정상, 생명표 범위 밖 연령, 금액 오류, 성별 값 오류, 계약번호 공백 중복
T2 한 계약에 오류 여러 개: 한 번에 하나만 보이는지, 순차 수정으로 모두 찾는지
T3 상쇄되는 오류: (가) 계약별 BEL은 그대로인데 항목이 서로 상쇄 (나) 칸 합계가 상쇄
T4 난수 시드 5개 반복: 한 시드에 맞춘 결과가 아닌지
T5 집계 대사 분류: 계약별 오차가 쌓인 "쏠림"과 계약별 차이로 설명 안 되는 "집계 오류"를 구분하는지
T6 입력 오류 전수 점검: 열별 잘못된 값·관계·중복 69개 사례와 무작위 조합 3,000행
결과: verification/bulk_out/limit_tests.csv
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import bulk_validation as B

SEED = 20261215
results = []     # (시험, 항목, 기대, 결과, 통과 여부)


def rec(test, item, expect, got, ok):
    results.append({"시험": test, "항목": item, "기대": expect, "결과": got, "통과": bool(ok)})
    print(f"  [{'통과' if ok else '실패'}] {item}: 기대 {expect} / 결과 {got}")


# ---------------------------------------------------------------- T1
def t1(lt):
    print("\n=== T1 입력 오류 7종 ===")
    df, _ = B.generate(500, SEED, lt)
    base = df.iloc[:7].copy()
    dirty = []
    r = base.iloc[0].copy(); r["premium"] = np.nan;                       dirty.append((r, "필수값 누락"))
    r = base.iloc[1].copy(); r["term"] = 10; r["pay_term"] = 15;           dirty.append((r, "납입·보험기간 오류"))
    r = base.iloc[2].copy(); r["term"] = 12; r["pay_term"] = 12;           dirty.append((r, "납입·보험기간 오류"))
    r = base.iloc[3].copy(); r["age"] = 85; r["term"] = 20; r["pay_term"] = 20; dirty.append((r, "생명표 적용 연령 범위 밖"))
    r = base.iloc[4].copy(); r["sum_assured"] = -100_000_000;              dirty.append((r, "금액 오류"))
    r = base.iloc[5].copy(); r["sex"] = "X";                               dirty.append((r, "성별 값 오류"))
    r = base.iloc[6].copy(); r["policy_no"] = str(df.iloc[10]["policy_no"]) + " "; dirty.append((r, "계약번호 중복"))
    labels = ["필수값 누락", "납입기간>보험기간", "보험기간 12년(비정상)", "연령 85세+20년(생명표 범위 밖)", "가입금액 음수"]
    rows = []
    for k, (r, why) in enumerate(dirty):
        r = r.copy(); r["source_row_id"] = 10_000 + k
        if dirty[k][1] != "계약번호 중복":
            r["policy_no"] = f"D{k:03d}"
        rows.append(r)
    src = pd.concat([df, pd.DataFrame(rows)], ignore_index=True)
    expect = {10_000 + k: dirty[k][1] for k in range(len(dirty))}

    # 산출모형 쪽 선별(검증기와 별도로 작성): 규칙 하나씩 빼고 돌려, 빠뜨린 규칙의 행이 계산에 섞였을 때 잡히는지 본다
    def engine_filter(d, skip=None):
        keep = pd.Series(True, index=d.index)
        rules = {
            "필수값 누락": d[["policy_no", "sex", "age", "term", "pay_term", "sum_assured", "premium"]].isna().any(axis=1),
            "납입·보험기간 오류": ~d["term"].isin([10, 15, 20]) | (d["pay_term"] > d["term"]) | (d["pay_term"] <= 0),
            "생명표 적용 연령 범위 밖": (d["age"] + d["term"] - 1) >= len(lt),
            "금액 오류": (d["sum_assured"] <= 0) | (d["premium"] <= 0),
            "성별 값 오류": ~d["sex"].isin(["M", "F"]),
            "계약번호 중복": d["policy_no"].astype(str).str.strip().str.upper().duplicated(keep="first"),
        }
        for name, bad in rules.items():
            if name != skip:
                keep &= ~bad.fillna(True)
        return d[keep]

    def run(skip):
        calc = engine_filter(src, skip)
        cf, bel = B.engine(calc, lt)
        return B.validate(src, cf, bel, B.aggregate(calc, bel), lt)

    fl, sm, _ = run(None)
    rec("T1", "모든 규칙 적용: 경고 0건, 입력 대사 일치", "경고 0, 제외 7", f"경고 {len(fl)}, 제외 {sm['제외']}, 대사 {sm['대사 일치(원천=정상+제외)']}",
        len(fl) == 0 and sm["제외"] == 7 and sm["대사 일치(원천=정상+제외)"])
    rec("T1", "제외 사유 집계", "필수값1·납입보험기간2·연령1·금액1·성별1·계약번호중복1", str(sm["제외 사유"]),
        sm["제외 사유"] == {"납입·보험기간 오류": 2, "필수값 누락": 1, "생명표 적용 연령 범위 밖": 1, "금액 오류": 1, "성별 값 오류": 1, "계약번호 중복": 1})
    for rule in ["필수값 누락", "납입·보험기간 오류", "생명표 적용 연령 범위 밖", "금액 오류", "성별 값 오류", "계약번호 중복"]:
        fl, sm, _ = run(rule)
        want = {i for i, w in expect.items() if w == rule}
        got = set(fl.source_row_id)
        reasons = set(fl["항목"])
        rec("T1", f"산출모형이 '{rule}' 규칙을 빠뜨림", f"{sorted(want)} 경고, 사유 {rule}", f"{sorted(got)} 경고, 사유 {sorted(reasons)}",
            got == want and reasons == {rule})


# ---------------------------------------------------------------- T2
def t2(lt):
    print("\n=== T2 한 계약에 오류 여러 개 ===")
    df, _ = B.generate(2000, SEED, lt)
    short = df[(df.pay_term < df.term) & (df.term >= 10)]["source_row_id"].values[:20]
    faults, key = {}, {}
    for r in short:
        term = int(df.set_index("source_row_id").loc[r, "term"]); pay = int(df.set_index("source_row_id").loc[r, "pay_term"])
        faults[int(r)] = [("q_shift", 0), ("lapse_omit", 3), ("prem_after_end", pay)]
        key[int(r)] = ["사망률", "해지건수", "보험료"]
    rounds, found = 0, {r: [] for r in faults}
    cur = {r: list(f) for r, f in faults.items()}
    first_round = None
    while True:
        cf, bel = B.engine(df, lt, {r: f for r, f in cur.items() if f})
        fl, sm, _ = B.validate(df, cf, bel, B.aggregate(df, bel), lt)
        fl = fl.drop_duplicates("source_row_id")
        if fl.empty:
            break
        rounds += 1
        if first_round is None:
            first_round = fl["항목"].value_counts().to_dict()
        for row in fl.itertuples():
            found[row.source_row_id].append(row.항목)
            kind = {"사망률": "q_shift", "해지건수": "lapse_omit", "보험료": "prem_after_end"}.get(row.항목)
            cur[row.source_row_id] = [f for f in cur[row.source_row_id] if f[0] != kind]
        if rounds > 6:
            break
    ok = all(found[r] == key[r] for r in faults)
    rec("T2", "첫 실행에서 보이는 항목(계약마다 첫 항목만)", "사망률 20건", str(first_round), first_round == {"사망률": 20})
    rec("T2", "한 계약에 3개 오류를 순서대로 수정하며 재실행", "3라운드, 계약마다 사망률→해지건수→보험료", f"{rounds}라운드, 일치 {ok}", rounds == 3 and ok)


# ---------------------------------------------------------------- T3
def splice(cf, bel, df, rid, mut=None, edit=None):
    """한 계약의 현금흐름·BEL을 변이를 적용한 값으로 바꿔 끼운다."""
    row = df[df.source_row_id == rid]
    c2, b2 = B.engine(row, lt_g, mut=mut)
    c2 = c2.copy()
    if edit:
        edit(c2)
    cf = pd.concat([cf[cf.source_row_id != rid], c2], ignore_index=True)
    bel = bel.copy(); bel[rid] = b2.iloc[0] if not edit else float(c2["현가순유출"].sum())
    return cf, bel


def t3(lt):
    global lt_g
    lt_g = lt
    print("\n=== T3 상쇄되는 오류 ===")
    df, _ = B.generate(2000, SEED, lt)
    cf, bel = B.engine(df, lt)
    # (가) 보험료와 사업비가 같은 금액만큼 함께 커져 계약별 BEL이 그대로
    ids = [int(x) for x in df[df.term >= 10]["source_row_id"].values[:30]]
    cf2, bel2 = cf.copy(), bel.copy()
    m = cf2.source_row_id.isin(ids) & (cf2.t == 3)
    cf2.loc[m, "보험료"] += 5000.0
    cf2.loc[m, "사업비"] += 5000.0                         # 현가순유출 = 보험금현가 + (사업비 - 보험료)현가 이므로 변화 없음
    fl, sm, ad = B.validate(df, cf2, bel2, B.aggregate(df, bel2), lt)
    bel_only = ((bel2 - bel).abs() > B.TOL_AMT).sum()
    rec("T3", "(가) 보험료·사업비 동시 오류: 계약별 BEL만 비교했다면", "경고 0 (놓침)", f"BEL 차이 경고 {bel_only}건", bel_only == 0)
    items = fl.drop_duplicates("source_row_id")["항목"].value_counts().to_dict()
    rec("T3", "(가) 항목별 연도별 점검으로는", "30건 모두 보험료 항목 3년차", f"{items}, 연도 {sorted(set(fl.drop_duplicates('source_row_id')['연도']))}",
        items == {"보험료": 30} and set(fl["연도"].dropna()) == {3})
    # (나) 칸 합계 상쇄: 같은 조건의 계약 두 건에 사망률 +1%와 반대 방향 오류를 주어 칸 합계가 맞게 만든다
    a = df.iloc[0:1].copy(); b = a.copy(); b["source_row_id"] = 90_001; b["policy_no"] = "TWIN"
    d2 = pd.concat([df, b], ignore_index=True)
    cfx, belx = B.engine(d2, lt)
    ra, rb = int(a.source_row_id.iloc[0]), 90_001
    ca, ba = B.engine(d2[d2.source_row_id == ra], lt, mut={"q_mult": 1.01}); target = ba.iloc[0] - belx[ra]
    lo, hi = 0.5, 1.0
    for _ in range(80):                                      # B의 사망률 배수를 이분법으로 찾아 합계 오차를 0으로
        mid = (lo + hi) / 2
        cb, bb = B.engine(d2[d2.source_row_id == rb], lt, mut={"q_mult": mid})
        if (bb.iloc[0] - belx[rb]) + target > 0:
            hi = mid
        else:
            lo = mid
    cb, bb = B.engine(d2[d2.source_row_id == rb], lt, mut={"q_mult": (lo + hi) / 2})
    cf3 = pd.concat([cfx[~cfx.source_row_id.isin([ra, rb])], ca, cb], ignore_index=True)
    bel3 = belx.copy(); bel3[ra] = ba.iloc[0]; bel3[rb] = bb.iloc[0]
    fl, sm, ad = B.validate(d2, cf3, bel3, B.aggregate(d2, bel3), lt)
    cell = abs((bel3[ra] + bel3[rb]) - (belx[ra] + belx[rb]))
    rec("T3", "(나) 두 계약의 오류를 서로 상쇄: 두 계약 합계 오차", "0.001원 이하", f"{cell:.2e}원, 집계 불일치 {sm['집계 불일치 셀']}셀", cell < B.TOL_AGG and sm["집계 불일치 셀"] == 0)
    got = fl.drop_duplicates("source_row_id").set_index("source_row_id")["항목"].to_dict()
    rec("T3", "(나) 계약별 점검으로는", "두 계약 모두 사망률", str(got), got == {ra: "사망률", rb: "사망률"})


# ---------------------------------------------------------------- T4
def t4(lt):
    print("\n=== T4 난수 시드 5개 x 10,000건 ===")
    seeds = [11, 22, 33, 44, 55]
    tot = {"심은": 0, "탐지": 0, "누락": 0, "오탐": 0, "정상경고": 0, "항목불일치": 0}
    for sd in seeds:
        df, _ = B.generate(10000, sd, lt)
        cf, bel = B.engine(df, lt)
        fl0, sm0, _ = B.validate(df, cf, bel, B.aggregate(df, bel), lt)
        bad, faults, key = B.make_faulty(df, 10, sd, lt)
        bcf, bbel = B.engine(bad, lt, faults)
        bfl, bsm, _ = B.validate(bad, bcf, bbel, B.aggregate(bad, bbel), lt)
        res, missed, fa = B.evaluate(key, bfl)
        tot["심은"] += len(key); tot["탐지"] += int(res["탐지"].sum()); tot["누락"] += missed; tot["오탐"] += fa
        tot["정상경고"] += len(fl0); tot["항목불일치"] += int((~(res["항목 일치"] & res["연도 일치"])).sum())
        print(f"  시드 {sd}: 심은 {len(key)}, 탐지 {int(res['탐지'].sum())}, 누락 {missed}, 오탐 {fa}, 정상 데이터 경고 {len(fl0)}")
    rec("T4", f"시드 {len(seeds)}개 합계", "누락 0, 오탐 0, 정상 경고 0, 항목·연도 불일치 0", str(tot),
        tot["누락"] == 0 and tot["오탐"] == 0 and tot["정상경고"] == 0 and tot["항목불일치"] == 0)


# ---------------------------------------------------------------- T5
def t5(lt):
    print("\n=== T5 집계 대사 분류 ===")
    df, _ = B.generate(10000, SEED, lt)
    cf, bel = B.engine(df, lt)
    def types(src, cf_, bel_, agg):
        fl, sm, ad = B.validate(src, cf_, bel_, agg, lt)
        return (ad["유형"].value_counts().to_dict() if len(ad) else {}), fl.source_row_id.nunique()
    t, n = types(df, cf, bel, B.aggregate(df, bel))
    rec("T5", "정상 데이터", "집계 경고 없음", f"{t}, 계약별 경고 {n}", t == {} and n == 0)
    b2 = bel + 0.009                                         # 계약마다 +0.009원: 계약별 0.01원 기준은 통과
    t, n = types(df, cf, b2, B.aggregate(df, b2))
    rec("T5", "계약마다 +0.009원 쏠림", "15개 칸 모두 쏠림, 계약별 경고 0", f"{t}, 계약별 경고 {n}", t == {"쏠림": 15} and n == 0)
    dfw = df.copy(); dfw.loc[0, "age"] = dfw.loc[0, "age"] + 10 if dfw.loc[0, "age"] <= 50 else dfw.loc[0, "age"] - 10
    t, n = types(df, cf, bel, B.aggregate(dfw, bel))
    rec("T5", "집계에서 계약 1건을 잘못된 연령대에 배정", "집계 오류 2칸(빠진 칸·늘어난 칸)", f"{t}, 계약별 경고 {n}", t == {"집계 오류": 2} and n == 0)
    agg = B.aggregate(df, bel); agg.loc[0, "BEL"] += bel.iloc[0]
    t, n = types(df, cf, bel, agg)
    rec("T5", "집계에서 계약 1건을 합계에 두 번 더함", "집계 오류 1칸", f"{t}, 계약별 경고 {n}", t == {"집계 오류": 1} and n == 0)


# ---------------------------------------------------------------- T6
def t6(lt):
    import input_fuzz as F
    print("\n=== T6 입력 오류 전수 점검 ===")
    nl = len(lt)

    def screen(rows):
        acc, exc = B.screen_inputs(pd.DataFrame(rows), nl)
        return {pos for _, _, pos in exc}

    res, miss, fe, crash = F.run(screen)
    rec("T6", "열별 잘못된 값·관계·중복·유효 경계값 사례", "놓침 0, 오제외 0, 멈춤 0", f"{res} {miss[:3]} {fe[:3]} {crash[:2]}",
        res["놓침(잘못된 입력을 받아들임)"] == 0 and res["오제외(유효한 입력을 제외)"] == 0 and res["멈춤"] == 0)
    df, _ = B.generate(10000, SEED, lt)
    acc, exc = B.screen_inputs(df, nl)
    rec("T6", "정상 10,000건은 모두 반영(오제외 없음)", "제외 0", f"반영 {len(acc)}, 제외 {len(exc)}", len(exc) == 0 and len(acc) == 10000)
    rng = np.random.default_rng(SEED)
    cols = list(F.BAD)
    rows = []
    for r in df.sample(3000, random_state=1).to_dict("records"):
        for c in rng.choice(cols, size=int(rng.integers(1, 4)), replace=False):
            vals = F.BAD[c]; r[c] = vals[int(rng.integers(len(vals)))]
        rows.append(r)
    acc2, exc2 = B.screen_inputs(pd.DataFrame(rows), nl)
    rec("T6", "무작위로 1~3개 칸을 망가뜨린 3,000행", "모두 제외", f"반영 {len(acc2)}, 제외 {len(exc2)}", len(acc2) == 0 and len(exc2) == 3000)


def main():
    B.OUT.mkdir(parents=True, exist_ok=True)
    lt = B.load_lt()
    for f in (t1, t2, t3, t4, t5, t6):
        try:
            f(lt)
        except Exception as e:                                   # 시험 자체가 깨지면 숨기지 않고 실패로 기록
            import traceback; traceback.print_exc()
            rec(f.__name__.upper(), "시험 실행", "정상 종료", f"예외 {type(e).__name__}: {e}", False)
    pd.DataFrame(results).to_csv(B.OUT / "limit_tests.csv", index=False, encoding="utf-8-sig")
    n_ok = sum(r["통과"] for r in results)
    print(f"\n한계 보완 시험: {n_ok}/{len(results)} 통과")
    sys.exit(0 if n_ok == len(results) else 1)


if __name__ == "__main__":
    main()
