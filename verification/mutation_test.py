"""검증기의 탐지력 시험 (설계하지 않은 오류 포함).

  python verification/mutation_test.py

1) 연결 시험: 3단계 engine()이 기존 노트북 모형(baseline/v1 현금흐름)과 같은 값을 내는지
2) 변이 시험: 검증기가 따로 겨냥하지 않은 오류 13종을 산출모형 전체에 넣고 어디까지 잡는지(놓치는 것도 그대로 기록)
3) 공유 입력 시험: 산출모형과 검증기가 같은 잘못된 입력을 읽으면 못 잡는다는 것을 확인(구조적 한계)
4) 크기 시험: 오류를 점점 줄여 가며 몇 원 규모부터 놓치는지
결과: verification/bulk_out/mutation_results.csv, mutation_sweep.csv
"""
import json, sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import bulk_validation as B

N, SEED = 1000, 20261215

MUTANTS = [  # (이름, 설명, engine mut, 검증기가 연도별로 직접 보는 항목인가)
    ("사업비 누락", "유지비 β·P 계산 안 함", {"no_expense": True}, False),
    ("초기비 누락", "첫해 α·P 계산 안 함", {"no_alpha": True}, False),
    ("초기비 매년 반영", "α·P를 첫해 1회가 아니라 매년", {"alpha_every_year": True}, False),
    ("납입 종료 후 유지비", "납입이 끝난 뒤에도 유지비 계상", {"exp_after_pay": True}, False),
    ("할인율 오타", "3.0% 대신 3.3%", {"I": 0.033}, False),
    ("보험금 할인 시점", "보험금을 연말이 아니라 연초 기준으로 할인", {"claim_vb": True}, False),
    ("보험료 할인 시점", "보험료를 연초가 아니라 연말 기준으로 할인", {"prem_ve": True}, False),
    ("만기 한 해 일찍 종료", "마지막 연도 현금흐름 누락", {"term_off": True}, True),
    ("생명표 남녀 열 바꿈", "남자 계약에 여자 사망률, 반대도 동일", {"sex_swap": True}, True),
    ("해지·사망 순서 뒤바뀜", "해지를 먼저 적용", {"lapse_first": True}, True),
    ("보험료 입력 반올림", "보험료를 원 단위로 반올림", {"round_P": True}, True),
    ("사망률 1% 과대", "사망률 x 1.01", {"q_mult": 1.01}, True),
    ("해지율 5.1%", "해지율 5% 대신 5.1%", {"W": 0.051}, True),
]


def run(df, lt, mut=None, lt_validator=None, clean_bel=None):
    cf, bel = B.engine(df, lt, mut=mut)
    fl, sm, ad = B.validate(df, cf, bel, B.aggregate(df, bel), lt_validator if lt_validator is not None else lt)
    flagged_ids = set(fl.source_row_id)
    if clean_bel is None:
        clean_bel = B.engine(df, lt)[1]
    affected = set(bel.index[(bel - clean_bel).abs() > 1e-9])           # 오류로 BEL이 실제로 달라진 계약
    hit = len(flagged_ids & affected)
    return {"영향 계약": len(affected), "그중 경고": hit, "탐지율(영향 계약 중, %)": round(100 * hit / len(affected), 1) if affected else None,
            "경고 계약": len(flagged_ids), "집계 불일치 셀": sm["집계 불일치 셀"],
            "BEL 합계 오차(원)": sm["합계 BEL 산출모형"] - sm["합계 BEL 독립"], "경고 항목": fl["항목"].value_counts().to_dict()}


def link_test(lt):
    """engine()으로 기준 계약(40세 남, 20년, 전기납, 보험금 1억, P0)을 계산해 노트북 모형 기준선(baseline/v1)과 비교."""
    sc = json.load(open(B.BASE / "scalars.json"))
    base = pd.read_csv(B.BASE / "base_contract_cashflow.csv", encoding="utf-8-sig")
    one = pd.DataFrame([{"source_row_id": 1, "policy_no": "BASE", "sex": "M", "age": 40, "term": 20, "pay_term": 20,
                         "sum_assured": 100_000_000, "premium": float(sc["P0"])}])
    cf, bel = B.engine(one, lt)
    cf = cf.sort_values("t").reset_index(drop=True)
    diffs = {"사망률": np.abs(cf["사망률"] - base["사망률"]).max(), "유지계약": np.abs(cf["유지계약"] - base["연초유지"]).max(),
             "해지건수": np.abs(cf["해지건수"] - base["해지"]).max(), "보험료": np.abs(cf["보험료"] - base["보험료"]).max(),
             "보험금": np.abs(cf["보험금"] - base["보험금"]).max(), "BEL": abs(bel.iloc[0] - float(sc["BEL_base"]))}
    return diffs, all(d < 1e-6 for d in diffs.values())


def main():
    lt = B.load_lt()
    df, _ = B.generate(N, SEED, lt)
    ok = True

    print("=== 1) 연결 시험: engine() vs 노트북 모형(baseline/v1) ===")
    d, good = link_test(lt)
    for k, v in d.items():
        print(f"  {k}: 최대 차이 {v:.3g}")
    print("  ->", "일치" if good else "불일치"); ok &= good

    print(f"\n=== 2) 변이 시험 (계약 {N:,}건 전체에 오류 적용) ===")
    rows = []
    clean = B.engine(df, lt)[1]
    for name, desc, mut, direct in MUTANTS:
        r = run(df, lt, mut, clean_bel=clean)
        if r["그중 경고"] == r["영향 계약"]:
            verdict = "영향 계약 전수 탐지"
        elif r["그중 경고"] > 0:
            verdict = "일부 탐지"
        elif r["집계 불일치 셀"] > 0:
            verdict = "집계만 탐지"
        else:
            verdict = "미탐지"
        rows.append({"오류": name, "설명": desc, **r, "판정": verdict})
        print(f"  {name:14s} 영향 {r['영향 계약']:>4}건 중 경고 {r['그중 경고']:>4} ({r['탐지율(영향 계약 중, %)']:>5}%) 집계셀 {r['집계 불일치 셀']:>2} "
              f"BEL오차 {r['BEL 합계 오차(원)']:>14,.0f}원 -> {verdict}  {r['경고 항목']}")
        ok &= verdict != "미탐지"

    print("\n=== 3) 공유 입력 시험 ===")
    bad = lt.copy(); bad.loc[bad["age"] == 45, "q_m"] *= 5     # 생명표 45세 남자 사망률 변조
    both = run(df, bad, None, lt_validator=bad, clean_bel=clean)
    only = run(df, bad, None, lt_validator=lt, clean_bel=clean)
    print(f"  산출모형과 검증기가 같은 변조 표를 읽음   : 경고 {both['경고 계약']}건, 집계 불일치 {both['집계 불일치 셀']}셀 (탐지 불가)")
    print(f"  산출모형만 변조 표, 검증기는 원본 표를 읽음: 경고 {only['경고 계약']}건, 집계 불일치 {only['집계 불일치 셀']}셀")
    rows.append({"오류": "공유 입력 변조(양쪽이 같은 표)", "설명": "생명표 45세 남자 사망률 x5, 양쪽 모두 변조 표 사용",
                 **both, "판정": "미탐지(구조적 한계)" if both["경고 계약"] == 0 else "탐지"})
    ok &= both["경고 계약"] == 0 and only["경고 계약"] > 0     # 한계가 사라졌거나 대조가 무력해졌다면 점검이 필요
    pd.DataFrame(rows).to_csv(B.OUT / "mutation_results.csv", index=False, encoding="utf-8-sig")

    print("\n=== 4) 크기 시험: 오류를 줄여 가며 어디까지 잡는지 ===")
    sweeps = [("할인율 +Δ", "I", [0.01, 0.001, 1e-4, 1e-5, 1e-6], lambda d: B.I + d),
              ("사망률 배수 1+Δ", "q_mult", [0.1, 0.01, 1e-3, 1e-4, 1e-5], lambda d: 1 + d),
              ("해지율 +Δ", "W", [0.01, 1e-3, 1e-4, 1e-5, 1e-6], lambda d: B.W + d)]
    out = []
    for label, key, deltas, f in sweeps:
        for d in deltas:
            r = run(df, lt, {key: f(d)}, clean_bel=clean)
            out.append({"오류": label, "Δ": d, "영향 계약": r["영향 계약"], "경고 계약": r["경고 계약"], "탐지율(%)": r["탐지율(영향 계약 중, %)"],
                        "집계 불일치 셀": r["집계 불일치 셀"], "BEL 합계 오차(원)": r["BEL 합계 오차(원)"]})
            print(f"  {label:14s} Δ={d:<7g} 경고 {r['그중 경고']:>4}/{r['영향 계약']} ({r['탐지율(영향 계약 중, %)']:>5}%) 집계셀 {r['집계 불일치 셀']:>2} BEL합계오차 {r['BEL 합계 오차(원)']:>12,.2f}원")
    pd.DataFrame(out).to_csv(B.OUT / "mutation_sweep.csv", index=False, encoding="utf-8-sig")
    print("\n변이 시험 판정:", "통과(기대한 한계 포함)" if ok else "점검 필요")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
