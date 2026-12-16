"""같은 가입 집단을 추적해 경과연도별 이탈률을 만들고, 추출값을 두 가지 독립 출처로 검증한다.

  python verification/public_lapse/same_cohort_hazard.py

자료: 생보협회 공시실 회사별 2분기 경영공시(2024·2025·2026). 각 파일은 당해(6월)와 전년 동기 값을 함께 싣는다.
계약유지율은 보험료 금액 기준이며 k회차는 "k개월차 시점에 남은 같은 가입 집단"이다.
같은 집단 추적: 전년 6월의 k회차와 올해 6월의 (k+12)회차는 같은 집단이므로
  (k+1)년차 이탈률 = 1 - 유지율(올해, k+12회차) / 유지율(전년, k회차),  1년차 = 1 - 유지율(올해, 13회차)/100.

검증 규칙 (적용 순서)
 1. 추출 검산: 공시표의 세 번째 숫자 = 증감(당해 - 전년). 맞지 않는 행은 추출 단계에서 버린다(extract_klia_persistency.py).
 2. 금감원 FISIS 대조: 13·25회차를 FISIS(같은 금감원 보고서 기준) 값과 비교, 회사-연도 파일에서 하나라도 0.15를 넘게 다르면 그 파일 전체를 제외한다.
 3. 해약률 등 참고 항목은 계산에 쓰지 않는다. 이탈률이 1 이상이면 제외한다. 0 미만(집단 구성이 달라 생기는 불가능한 값)은 제외하면 중앙값이 위로 치우치므로
    제외하지 않고 포함하되 개수를 기록한다(제외 시 3년차 14.9->16.3%, 7년차 8.1->9.0%).
이 값은 해지만이 아니라 효력상실·사망 등 모든 이탈을 포함하고, 회사 전체 상품의 평균이다.
"""
import re
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
GRADES = (13, 25, 37, 49, 61, 73, 85)
FISIS_TOL = 0.15
FISIS_NAMES = {"DB생명": "DB", "KB라이프생명": "KB라이프", "교보라이프플래닛생명": "교보라이프플래닛", "교보생명": "교보", "NH농협생명": "농협",
               "동양생명": "동양", "라이나생명": "라이나", "메트라이프생명": "메트라이프", "미래에셋생명": "미래에셋", "BNP파리바카디프생명": "비엔피파리바카디프",
               "삼성생명": "삼성", "신한라이프생명": "신한라이프", "IBK연금보험": "아이비케이연금", "iM라이프": "아이엠라이프", "ABL생명": "에이비엘",
               "AIA생명": "에이아이에이", "처브라이프생명": "처브라이프", "KDB생명": "케이디비", "푸본현대생명": "푸본현대", "하나생명": "하나", "한화생명": "한화",
               "흥국생명": "흥국"}


def load_panel():
    return pd.read_csv(HERE / "input_klia_persistency_panel.csv", encoding="utf-8-sig")


def fisis_table():
    f = pd.read_csv(ROOT / "baseline" / "v1" / "input_fisis_persistency_life.csv", encoding="utf-8-sig")
    f["key"] = f["finance_nm"].map(lambda s: re.sub(r"(주식회사|\(.*?\)|\s|생명보험|보험)", "", s).replace("생명", ""))
    return f


def fisis_check(panel):
    """회사-연도 파일별로 13·25회차 당해 값을 FISIS와 대조. 반환: (대조표, 제외할 (연도, 회사) 집합)."""
    f = fisis_table(); rows = []
    for r in panel[panel["회차"].isin([13, 25])].itertuples():
        key = FISIS_NAMES[r.회사]
        m = f[(f["key"].str.replace("생명", "") == key.replace("생명", "")) & (f["base_month"] == r.연도 * 100 + 6)]
        if len(m) != 1:
            continue
        v = float(m.iloc[0][f"{r.회차}회차 계약유지율"])
        rows.append({"연도": r.연도, "회사": r.회사, "회차": r.회차, "공시 PDF": r.당해, "FISIS": v, "차이": r.당해 - v})
    t = pd.DataFrame(rows)
    bad = t[t["차이"].abs() > FISIS_TOL]
    return t, set(zip(bad["연도"], bad["회사"]))


def cross_year_check(panel):
    """T년 파일의 전년 동기 값 = T-1년 파일의 당해 값이어야 한다(두 파일은 서로 다른 보고서)."""
    a = panel.merge(panel, left_on=["회사", "회차", panel["연도"] - 1], right_on=["회사", "회차", "연도"], suffixes=("_T", "_P"))
    a["차이"] = a["전년동기_T"] - a["당해_P"]
    return a[["회사", "회차", "연도_T", "전년동기_T", "당해_P", "차이"]].rename(columns={"연도_T": "연도"})


def observations(panel=None):
    panel = load_panel() if panel is None else panel
    _, excl = fisis_check(panel)
    p = panel[panel["회차"] > 0]
    p = p[[(y, c) not in excl for y, c in zip(p["연도"], p["회사"])]]
    cur = p.set_index(["회사", "연도", "회차"])["당해"]
    prv = p.set_index(["회사", "연도", "회차"])["전년동기"]
    obs = []
    for (co, y, k), v in cur.items():
        if k == 13:
            obs.append((co, y, 1, 1 - v / 100))
        if k >= 25:
            base = cur.get((co, y - 1, k - 12), prv.get((co, y, k - 12), np.nan))   # 전년 값: 전년 파일 우선, 없으면 올해 파일의 전년 동기
            if not np.isnan(base):
                obs.append((co, y, (k - 1) // 12, 1 - v / base))
    return pd.DataFrame(obs, columns=["회사", "연도", "경과연도", "이탈률"]), excl


def summary(only=None):
    o, _ = observations()
    o = o if only is None else o[o["회사"].isin(only)]
    rows = []
    for yr, g in o.groupby("경과연도"):
        ok = g[g["이탈률"] < 1]["이탈률"]
        rows.append({"경과연도": yr, "관측수": len(g), "회사수": g["회사"].nunique(), "음수(포함됨)": int((g["이탈률"] < 0).sum()), "평균": ok.mean(),
                     "중앙값": ok.median(), "25분위": ok.quantile(.25), "75분위": ok.quantile(.75), "최소": ok.min(), "최대": ok.max()})
    return pd.DataFrame(rows)


def by_vintage():
    o, _ = observations()
    ok = o[o["이탈률"] < 1]
    return ok.pivot_table(index="경과연도", columns="연도", values="이탈률", aggfunc="median")


if __name__ == "__main__":
    pd.set_option("display.width", 200)
    panel = load_panel()
    t, excl = fisis_check(panel)
    print(f"[검증 1] 공시 PDF 13·25회차 대 금감원 FISIS: {len(t)}건 중 |차이|<=0.15 {int((t['차이'].abs() <= FISIS_TOL).sum())}건. 제외 파일: {sorted(excl) or '없음'}")
    print(t[t["차이"].abs() > FISIS_TOL].to_string(index=False))
    x = cross_year_check(panel)
    print(f"[검증 2] 연도 간 일치(T년 전년동기 = T-1년 당해): {len(x)}건 중 |차이|<=0.15 {int((x['차이'].abs() <= FISIS_TOL).sum())}건, 정확히 일치(<=0.011) {int((x['차이'].abs() <= 0.011).sum())}건")
    print(x[x["차이"].abs() > FISIS_TOL].to_string(index=False))
    s = summary(); s.to_csv(HERE / "same_cohort_hazard.csv", index=False, encoding="utf-8-sig")
    print("[결과] 경과연도별 이탈률(세 해 통합)"); print(s.round(4).to_string(index=False))
    v = by_vintage(); v.to_csv(HERE / "same_cohort_hazard_by_year.csv", encoding="utf-8-sig")
    print("[안정성] 연도별 중앙값 (열 = 올해 파일 연도)"); print(v.round(4).to_string())
