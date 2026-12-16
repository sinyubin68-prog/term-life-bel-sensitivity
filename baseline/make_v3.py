"""기준선 v3: v2(공시 해지율 곡선)에서 사망률만 보험개발원 제9회 경험생명표로 바꾸고 α·보험료를 다시 산출한다. v1·v2는 건드리지 않는다.

  python baseline/make_v3.py            # baseline/v3/ 를 만든다(이미 있으면 저장된 값과 비교만 하고 차이가 있으면 종료코드 1)
  python baseline/make_v3.py --freeze   # baseline/v3/ 를 새로 저장

사망률: 보험개발원 공개 20~80세 5세 간격 값을 로그 선형 보간, 범위 밖은 가장 가까운 공개 연령의 경험/국민 비율 유지(step4c의 exp_table과 동일 함수).
이 표는 보험 가입자 전체의 사망률이다. 무해지 정기 상품 전용 위험률이 아니며, 기준 가정으로 채택했다고 해서 타당성이 확정된 것은 아니다.
해지율 W_VEC·할인율 3%·유지비 β 5%·평생 사업비율 15%는 v2와 같고, α와 P0는 같은 정의로 다시 구한다.
"""
import hashlib, json, platform, subprocess, sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "baseline")); sys.path.insert(0, str(ROOT / "verification"))
import make_v2 as M2
import step4c_kidi_mortality as K

V1, V2, V3 = M2.V1, M2.V2, ROOT / "baseline" / "v3"
TOL = 1e-9


def lt_v3():
    lt = pd.read_csv(V1 / "input_life_table_kosis.csv", encoding="utf-8-sig")
    return K.exp_table(lt)


def _parts():
    import nbformat
    nb = nbformat.read(ROOT / "term_life_bel_sensitivity.ipynb", as_version=4)
    src = next("".join(c.source) for c in nb.cells if c.cell_type == "code" and "def parts(" in "".join(c.source))
    fn = src[src.index("def parts("):src.index("c0, a0, g0")]
    lt = lt_v3()
    ns = {"pd": pd, "np": np, "q_map": dict(zip(lt["age"], lt["q_m"])), "AGE0": M2.AGE0, "TERM": M2.TERM, "S_ASSURED": M2.S}
    exec(fn, ns)
    return ns["parts"], lt


def build():
    orig = M2.load_parts
    M2.load_parts = _parts
    try:
        sc, cf, vb = M2.build()
    finally:
        M2.load_parts = orig
    sc["LT_SOURCE"] = "보험개발원 제9회 경험생명표(2024.04~, 5세 간격 공개값 로그 선형 보간) — verification/public_mortality/input_kidi_exp_life_table_9th.csv"
    return sc, cf, vb


def main():
    sc, cf, vb = build()
    if "--freeze" in sys.argv or not V3.exists():
        V3.mkdir(exist_ok=True)
        lt_v3().to_csv(V3 / "input_life_table_kosis.csv", index=False, encoding="utf-8-sig")   # 엔진이 읽는 파일명 유지(내용은 경험생명표)
        (V3 / "input_kidi_exp_life_table_9th.csv").write_bytes((ROOT / "verification/public_mortality/input_kidi_exp_life_table_9th.csv").read_bytes())
        (V3 / "input_klia_persistency_panel.csv").write_bytes((V2 / "input_klia_persistency_panel.csv").read_bytes())
        json.dump(sc, open(V3 / "scalars.json", "w"), ensure_ascii=False, indent=1)
        cf.to_csv(V3 / "base_contract_cashflow.csv", index=False, encoding="utf-8-sig")
        vb.to_csv(V3 / "bel_by_valuation_year.csv", index=False, encoding="utf-8-sig")
        sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
        man = {"baseline": "v3", "frozen_on": str(date.today()), "based_on": "v2 에서 사망률만 보험개발원 제9회 경험생명표로 변경, α·P0 재산출",
               "source_commit": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip(),
               "notebook_sha256": sha(ROOT / "term_life_bel_sensitivity.ipynb"),
               "inputs_sha256": {f: sha(V3 / f) for f in ("input_life_table_kosis.csv", "input_kidi_exp_life_table_9th.csv", "input_klia_persistency_panel.csv")},
               "environment": {"python": platform.python_version(), "pandas": pd.__version__, "numpy": np.__version__}}
        json.dump(man, open(V3 / "manifest.json", "w"), ensure_ascii=False, indent=1)
        print("baseline/v3 저장")
    old = json.load(open(V3 / "scalars.json"))
    bad = [k for k in ("P0", "ALPHA", "a0", "c0") if abs(float(old[k]) - float(sc[k])) > TOL * max(1, abs(float(sc[k])))]
    cfo = pd.read_csv(V3 / "base_contract_cashflow.csv", encoding="utf-8-sig")
    dcf = float(np.abs(cfo.to_numpy(float) - cf.to_numpy(float)).max())
    s2 = json.load(open(V2 / "scalars.json"))
    print(f"v3 재생성 비교: 스칼라 불일치 {bad or '없음'}, 현금흐름 최대 차이 {dcf:.2e}")
    print(f"P0 v2 {float(s2['P0']):,.2f} -> v3 {float(sc['P0']):,.2f}, α v2 {float(s2['ALPHA']):.4f} -> v3 {float(sc['ALPHA']):.4f}, BEL(기준) {float(sc['BEL_base']):.2e}")
    ok = not bad and dcf <= 1e-6 and abs(float(sc["BEL_base"])) < 1e-6
    print("기준선 v3 판정:", "일치" if ok else "불일치")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
