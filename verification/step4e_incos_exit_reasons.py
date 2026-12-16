"""4단계 보강 5: 보험개발원 INCOS '보험계약성적표 Ⅰ'(2025.01~09, 전체 보험회사, 단위 건)로 정기보험의 계약 감소 사유를 실측한다.

자료: verification/public_incos/input_incos_contract_performance_*.xlsx (INCOS 보험통계연감 > 생명보험 > 보험계약성적표 Ⅰ을 사용자가 내려받음).
* 감소계약 열: 보험사고(사망 등), 만기, 효력상실, 해약, 기타감소. 정기는 '표준형' 사망담보 > 정기, '무저해지환급형' 사망담보 > 정기 두 행을 쓴다.
* 파일 기간이 12개월 미만이면 12/기간으로 연 환산한다. 기간이 가장 긴 파일을 시나리오에 쓴다. 분모는 (연초보유 + 당월말보유)/2 — 신계약이 해 중간에 들어오므로 근사다.
* '보험사고'는 사망만이 아니라 보험금 지급으로 소멸한 계약 전체다(사망 외 사고 포함 가능) -> 사망 몫의 상한에 가깝다.
* 계약 연차가 섞인 전체 보유계약의 한 해 단면이며, 같은 가입 집단 추적이 아니다.
용도: (1) 이탈 중 사망 몫 실측 -> 이중계상 범위 중 현실에 가까운 곳, (2) 공시 환산 해지율 수준의 교차 확인.
검증: 반복문 재계산이 엔진과 일치하는지(시나리오), 표의 감소계 = 사유 합이 맞는지.
"""
import sys
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import bulk_validation as B
import step4_sensitivity as S
import step4b_public_data as P

SRC_DIR = Path(__file__).parent / "public_incos"
COLS = ["연초", "연초금액", "신계약", "신계약금액", "부활", "부활금액", "기타증가", "기타증가금액", "증가계", "증가계금액",
        "보험사고", "보험사고금액", "만기", "만기금액", "퇴직", "퇴직금액", "효력상실", "효력상실금액", "해약", "해약금액",
        "기타감소", "기타감소금액", "감소계", "감소계금액", "연말", "연말금액"]


def months(rows):
    """파일 머리말('2025.01.01 ~ 2025.09.30')에서 기간 개월 수와 라벨을 읽는다(누계 기간 가정)."""
    a, b = [s.strip() for s in rows[1][0].split("~")]
    (y1, m1), (y2, m2) = [(int(s.split(".")[0]), int(s.split(".")[1])) for s in (a, b)]
    return (y2 - y1) * 12 + m2 - m1 + 1, rows[1][0]


def load(path):
    ws = openpyxl.load_workbook(path, data_only=True).active
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    mo, label = months(rows)
    unit = rows[1][-1] or ""
    fac = 1000.0 if "천건" in unit else 1.0          # 2023·2024 파일은 '천건' 단위(반올림됨), 2025 파일은 '건'
    cut = lambda: None
    out, section = {}, None
    for r in rows:
        name = (r[0] or "").strip()
        if name in ("표준형", "무저해지환급형"):
            section = name
        elif name in ("보 장 성", "저 축 성", "단체", "일반계정", "개인보험", "보장성", "저축성"):
            section = None if name in ("단체",) else section
        if name == "정기" and section:
            out[section] = {c: (None if x is None else x * (fac if i % 2 == 0 else 1.0)) for i, (c, x) in enumerate(zip(COLS, r[1:27]))}
    assert set(out) == {"표준형", "무저해지환급형"}, out.keys()
    return out, mo, label, fac


def main():
    files = sorted(SRC_DIR.glob("input_incos_contract_performance_*.xlsx"))
    loaded = [(f.name, *load(f)) for f in files]
    best = max(l[3] for l in loaded)
    loaded.sort(key=lambda x: (x[3], x[2]))            # 기간이 길고 건 단위인 파일을 시나리오에 쓴다
    name0, d, mo, label, _f = [l for l in loaded if l[3] == best and l[4] == 1.0][-1]
    rows = []
    for fn, dd, mm, lb, fc in loaded:
        for k, v in dd.items():
            e_ = (v["연초"] + v["연말"]) / 2
            sa = v['보험사고']
            note = f" [천건 단위 반올림: ±{0.5*fc:,.0f}건 오차]" if fc > 1 else ""
            if fc > 1 and sa < fc:
                print(f"   [{lb}] {k}: 보험사고 {sa:,.0f}건(반올림, 측정 불가 수준), 해약+실효율 {(v['효력상실']+v['해약'])/e_*12/mm*100:.2f}%{note}")
                continue
            print(f"   [{lb}] {k}: 보험사고율 {v['보험사고']/e_*12/mm*100:.3f}%, 해약+실효율 {(v['효력상실']+v['해약'])/e_*12/mm*100:.2f}% (연 환산, {mm}개월), 이탈 중 보험사고 {v['보험사고']/(v['보험사고']+v['효력상실']+v['해약'])*100:.2f}%{note}")
    for k, v in d.items():
        exp_ = (v["연초"] + v["연말"]) / 2
        dec = v["보험사고"] + v["만기"] + v["퇴직"] + v["효력상실"] + v["해약"] + v["기타감소"]
        assert abs(dec - v["감소계"]) <= max(0.5, 3 * _f), (k, dec, v["감소계"])
        ex = v["효력상실"] + v["해약"]
        rows.append({"구분": k, "연초보유(건)": v["연초"], "평균보유(건)": exp_, "보험사고": v["보험사고"], "효력상실": v["효력상실"], "해약": v["해약"],
                     "이탈 중 보험사고 비율(사고/(사고+실효+해약))": v["보험사고"] / (v["보험사고"] + ex),
                     "연 환산 보험사고율(평균보유 기준)": v["보험사고"] / exp_ * 12 / mo,
                     "연 환산 해약+실효율(평균보유 기준)": ex / exp_ * 12 / mo})
    r = pd.DataFrame(rows)
    S.OUT.mkdir(exist_ok=True)
    r.to_csv(S.OUT / "incos_exit_reasons.csv", index=False, encoding="utf-8-sig")
    print(f"[INCOS 보험계약성적표 Ⅰ] 시나리오 기준 파일: {label}, {mo}개월, 전체 보험회사, 정기(사망담보) / 감소계 = 사유 합 확인 통과")
    print(r.to_string(index=False, float_format=lambda x: f"{x:,.4f}"))
    lt = B.load_lt()
    df, _ = B.generate(S.N, S.SEED, lt)
    recs = df.to_dict("records"); qm, qf = lt["q_m"].tolist(), lt["q_f"].tolist()
    z = np.full(B.MAXT + 1, B.I); W0 = np.array(B.W, float)
    _, base = B.engine(df, lt)
    QB = P.qbar(df, lt)
    print(f"[이중계상 범위 대비] 기준선 {B.BASELINE}: 모형 평균 사망률 1~7년차 {QB[0]*100:.3f}~{QB[6]*100:.3f}%")
    ok, out = True, []
    for _, x in r.iterrows():
        sub = x["연 환산 보험사고율(평균보유 기준)"]
        Wr = np.maximum(W0 - sub, 0)
        _, br = B.engine(df, lt, mut={"W": Wr})
        a = np.array([P.ind_bel_c(rr, qm, qf, z, Wr) for rr in recs])
        ok &= float(np.abs(br.values - a).max()) <= 0.01
        v = (br - base).sum()
        out.append({"구분": x["구분"], "해지율에서 뺀 값(연)": sub, "BEL 합계 변화(원)": v})
        print(f"   {x['구분']}: 해지율에서 연 {sub*100:.3f}%p 제외 -> BEL 합계 변화 {v/1e8:+.2f}억원 (평균 사망률의 {sub/QB[:7].mean():.1f}배)")
    pd.DataFrame(out).to_csv(S.OUT / "incos_double_count.csv", index=False, encoding="utf-8-sig")
    print(f"   재계산 대조: {'일치' if ok else '불일치'}")
    w = pd.Series(W0[:7]).mean()
    mu = r.loc[r["구분"] == "무저해지환급형", "연 환산 해약+실효율(평균보유 기준)"].iloc[0]
    print(f"[교차 확인] 무저해지 정기 해약+실효율(연 환산) {mu*100:.1f}% vs 모형 기준 해지율 1~7년차 평균 {w*100:.1f}% (v1은 임의 5%) — 계약 연차가 섞인 전체 단면이라 직접 비교는 아님")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
