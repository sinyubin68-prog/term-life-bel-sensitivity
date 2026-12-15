"""1단계 기준선 고정 / 재현 점검 스크립트.

노트북을 임시 폴더에서 API 키 없이(저장된 CSV만 사용) 실행하고, 결과 변수를 CSV로 꺼낸다.
  python baseline/freeze_baseline.py --freeze   # baseline/v1/ 에 기준 결과를 새로 저장(최초 1회)
  python baseline/freeze_baseline.py            # 다시 실행해 baseline/v1/ 과 비교(차이 있으면 종료코드 1)

저장소의 README·CSV·노트북은 건드리지 않는다(모두 임시 폴더에서 실행).
"""
import argparse, hashlib, json, os, platform, shutil, subprocess, sys, tempfile
from datetime import date
from pathlib import Path

import nbformat
import pandas as pd
from nbclient import NotebookClient

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "baseline" / "v1"
NB = "term_life_bel_sensitivity.ipynb"
INPUTS = ["life_table_kosis.csv", "fisis_persistency_life.csv", "implied_annual_lapse.csv"]
TOL = 1e-6  # 원 단위 결과의 허용 절대오차(같은 코드·같은 입력이면 사실상 0이어야 함)

DUMP = r'''
import json, numpy as np, pandas as pd
_o = "__OUT__"
walk.to_csv(_o + "/walk.csv", index=False, encoding="utf-8-sig")
sens.reset_index().rename(columns={"index": "해지율 가정"}).to_csv(_o + "/lapse_sensitivity.csv", index=False, encoding="utf-8-sig")
if per_tbl:
    per.to_csv(_o + "/lapse_by_half_year.csv", index=False, encoding="utf-8-sig")
# 대표 계약(기준 가정) 기간별 현금흐름: Excel 독립 재산출(2단계)의 대조 기준
t = np.arange(TERM)
q = (pd.Series(AGE0 + t).map(q_map)).values
w = np.array(LAPSE["flat"])
L = np.concatenate([[1.0], np.cumprod((1 - q) * (1 - w))[:-1]])
d = L * q; l = (L - d) * w
v_b = (1 + I_BASE) ** -t; v_e = (1 + I_BASE) ** -(t + 1.0)
cf = pd.DataFrame({"경과연도": t, "연령": AGE0 + t, "사망률": q, "해지율": w,
    "연초유지": L, "사망": d, "해지": l, "연말유지": L - d - l,
    "보험료": L * P0, "유지비(β·P)": L * BETA * P0, "초기비(α·P)": np.where(t == 0, ALPHA * P0, 0.0),
    "보험금": d * S_ASSURED, "v_연초": v_b, "v_연말": v_e})
cf["PV보험금"] = cf["보험금"] * v_e
cf["PV보험료"] = cf["보험료"] * v_b
cf["PV사업비"] = (cf["유지비(β·P)"] + cf["초기비(α·P)"]) * v_b
cf.to_csv(_o + "/base_contract_cashflow.csv", index=False, encoding="utf-8-sig")
# 평가시점별 BEL(가입 후 k년 경과, 해당 연도 보험료 수납 직전): 잔여기간 현금흐름을 k 시점으로 할인
_vb = []
for k in range(TERM):
    s = cf.iloc[k:]
    pv_c = (s["보험금"] * (1 + I_BASE) ** -(s["경과연도"] - k + 1.0)).sum()
    pv_p = (s["보험료"] * (1 + I_BASE) ** -(s["경과연도"] - k * 1.0)).sum()
    pv_e = ((s["유지비(β·P)"] + s["초기비(α·P)"]) * (1 + I_BASE) ** -(s["경과연도"] - k * 1.0)).sum()
    _vb.append({"평가 경과연도": k, "잔여기간": TERM - k, "연령": AGE0 + k, "평가시점 유지계약": L[k],
                "PV보험금": pv_c, "PV사업비": pv_e, "PV보험료": pv_p, "BEL(집단)": pv_c + pv_e - pv_p,
                "BEL(유지계약 1건당)": (pv_c + pv_e - pv_p) / L[k]})
pd.DataFrame(_vb).to_csv(_o + "/bel_by_valuation_year.csv", index=False, encoding="utf-8-sig")
json.dump({"P0": repr(float(P0)), "ALPHA": repr(float(ALPHA)), "a0": repr(float(a0)), "c0": repr(float(c0)),
           "BEL_base": repr(float(bel(P0, w=LAPSE["flat"], i=I_BASE))),
           "PV_claims": repr(float(cf["PV보험금"].sum())), "PV_premium": repr(float(cf["PV보험료"].sum())),
           "PV_expense": repr(float(cf["PV사업비"].sum())),
           "h_med": [repr(float(x)) for x in h_med], "LT_SOURCE": LT_SOURCE, "LAPSE_SRC": LAPSE_SRC,
           "checks_passed": len(checks)},
          open(_o + "/scalars.json", "w"), ensure_ascii=False, indent=1)
'''


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def versions():
    v = {"python": platform.python_version()}
    for m in ["pandas", "numpy", "lifelib", "modelx", "nbclient"]:
        try:
            v[m] = __import__(m).__version__
        except Exception:
            v[m] = "미설치"
    return v


def run(dest, frozen_inputs=False):
    """frozen_inputs=True면 저장소 현재 CSV 대신 기준선에 보관한 입력으로 실행한다(코드 재현성만 점검)."""
    with tempfile.TemporaryDirectory() as tmp:
        for f in [NB, "lifelib_check.csv", *INPUTS]:
            if (ROOT / f).exists():
                shutil.copy(ROOT / f, tmp)
        if frozen_inputs:
            for f in INPUTS:
                shutil.copy(OUT / ("input_" + f), Path(tmp) / f)
        nb = nbformat.read(Path(tmp) / NB, as_version=4)
        nb.cells.append(nbformat.v4.new_code_cell(DUMP.replace("__OUT__", str(dest))))
        env_backup = {k: os.environ.pop(k) for k in ("KOSIS_KEY", "FISIS_KEY") if k in os.environ}
        os.environ["MPLBACKEND"] = "Agg"
        try:
            NotebookClient(nb, timeout=900, resources={"metadata": {"path": tmp}}).execute()
        finally:
            os.environ.update(env_backup)
        # lifelib 미설치면 노트북은 저장된 결과를 그대로 보여주므로, 재계산했는지를 따로 기록한다
        shutil.copy(Path(tmp) / "lifelib_check.csv", dest / "lifelib_check.csv")
    return _has("lifelib") and _has("modelx")


def _has(m):
    try:
        __import__(m)
        return True
    except ImportError:
        return False


def compare(a_dir, b_dir):
    bad = []
    for f in sorted(p.name for p in a_dir.glob("*.csv") if not p.name.startswith("input_")):
        a = pd.read_csv(a_dir / f, encoding="utf-8-sig")
        b = pd.read_csv(b_dir / f, encoding="utf-8-sig")
        added = [c for c in b.columns if c not in a.columns]   # 기준선 이후 추가된 열은 비교에서 제외(기준선 열은 모두 있어야 함)
        if added:
            print(f"  {f}: 기준선 이후 추가된 열 {added}")
        if any(c not in b.columns for c in a.columns) or len(a) != len(b):
            bad.append(f"{f}: 기준선 열이 없거나 행 수 다름"); continue
        b = b[list(a.columns)]
        num = a.select_dtypes("number").columns
        diff = (a[num] - b[num]).abs().max().max() if len(num) else 0.0
        same_txt = a.drop(columns=num).fillna("").astype(str).equals(b.drop(columns=num).fillna("").astype(str))
        if diff > TOL or not same_txt:
            bad.append(f"{f}: 최대 차이 {diff}")
        print(f"  {f:32s} 최대 절대차 {diff:.3g}  {'OK' if diff <= TOL and same_txt else '불일치'}")
    sa, sb = json.load(open(a_dir / "scalars.json")), json.load(open(b_dir / "scalars.json"))
    for k in ["P0", "PV_claims", "PV_premium", "PV_expense"]:
        d = abs(float(sa[k]) - float(sb[k]))
        print(f"  {k:32s} 차이 {d:.3g}")
        if d > TOL:
            bad.append(f"{k}: {d}")
    return bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--freeze", action="store_true")
    a = ap.parse_args()
    if a.freeze:
        if OUT.exists():
            sys.exit(f"{OUT} 가 이미 있음. 기준선은 덮어쓰지 않는다(새 기준은 v2 폴더로).")
        OUT.mkdir(parents=True)
        lifelib_ran = run(OUT)
        for f in INPUTS:
            shutil.copy(ROOT / f, OUT / ("input_" + f))
        commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        manifest = {"baseline": "v1", "frozen_on": date.today().isoformat(), "source_commit": commit,
                    "notebook_sha256": sha256(ROOT / NB),
                    "inputs_sha256": {f: sha256(ROOT / f) for f in INPUTS},
                    "lifelib_recomputed": bool(lifelib_ran), "environment": versions(),
                    "api_keys_used": False}
        json.dump(manifest, open(OUT / "manifest.json", "w"), ensure_ascii=False, indent=1)
        print("기준선 저장:", OUT)
        return
    with tempfile.TemporaryDirectory() as tmp:
        new = Path(tmp)
        if not run(new, frozen_inputs=True):
            print("  주의: lifelib 미설치 -> lifelib_check.csv는 재계산이 아니라 저장본 비교다")
        m = json.load(open(OUT / "manifest.json"))
        for f, h in m["inputs_sha256"].items():
            if sha256(ROOT / f) != h:
                print(f"  주의: 입력 {f} 이 기준선과 다름(API 갱신 가능). 기준선 입력은 baseline/v1/input_{f}")
        bad = compare(OUT, new)
    print("재현 성공" if not bad else "재현 실패: " + "; ".join(bad))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
