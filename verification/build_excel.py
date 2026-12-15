"""2단계: 대표 계약 BEL을 Excel 수식으로 독립 재산출하고 Python 기준선과 기간별로 대조한다.

  python verification/build_excel.py            # 정상 파일 생성 + 재계산 + 대조
  python verification/build_excel.py --inject   # 사망률 참조를 한 살 밀어 넣은 오류 파일도 만들어 탐지되는지 확인

- Excel의 계산 시트(입력·생명표·해지율·현금흐름·손계산)에는 Python 계산값을 넣지 않는다.
  입력은 계약 조건, 기초율 원자료, 고정 보험료 P0와 초기비 계수 α뿐이다.
- Python 중간값은 '대조' 시트에만 값으로 붙인다(계획서 3쪽).
- LibreOffice(soffice)로 수식을 다시 계산해 결과값을 파일에 저장한 뒤 읽어 판정한다.
"""
import argparse, json, shutil, subprocess, sys, tempfile
from pathlib import Path

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
import os
BASELINE = os.environ.get("BEL_BASELINE", "v1")
BASE = ROOT / "baseline" / BASELINE
OUT = ROOT / "verification" / ("" if BASELINE == "v1" else BASELINE)
TOL_AMT = 1.0      # 금액 허용오차(원): 계획서 6쪽 "계약별 BEL 절대 차이 1원 이내"
TOL_RATE = 1e-9    # 율·건수 허용오차

HDR = Font(bold=True)
INP = PatternFill("solid", fgColor="FFF2CC")   # 입력 셀
REF = PatternFill("solid", fgColor="E2EFDA")   # Python 값(대조 시트 전용)


def q(sheet, cell):
    return f"'{sheet}'!{cell}"


def build(path, inject=False):
    sc = json.load(open(BASE / "scalars.json"))
    lt = pd.read_csv(BASE / "input_life_table_kosis.csv", encoding="utf-8-sig")
    py_cf = pd.read_csv(BASE / "base_contract_cashflow.csv", encoding="utf-8-sig")
    py_bel = pd.read_csv(BASE / "bel_by_valuation_year.csv", encoding="utf-8-sig")
    n = len(py_cf)

    wb = Workbook()
    # ---------------- 설명 ----------------
    ws = wb.active; ws.title = "설명"
    lines = [
        "정기보험 대표 계약 BEL 독립 재산출 (계획서 2단계)",
        "",
        "목적: Python 모형(term_life_bel_sensitivity.ipynb의 parts·bel)과 별도로, 같은 계산 규칙을 Excel 수식으로 다시 계산해 기간별로 대조한다.",
        "계산 시트(입력·생명표·해지율·현금흐름·손계산)에는 Python 결과를 넣지 않았다. Python 값은 '대조' 시트에만 있다.",
        "노란 셀 = 입력값. 바꾸면 현금흐름과 BEL이 다시 계산된다(대조 시트는 기준 가정 전용).",
        "",
        "계산 규칙 (연 단위, 평가시점 = 가입 시점 연초 보험료 수납 직전)",
        "1) 연초 유지계약에서 보험료 수납, 유지비(β·P)·초기비(α·P, 첫해만) 지급",
        "2) 연중 사망: 사망 = 연초유지 × 사망률. 보험금은 연말 지급",
        "3) 사망 후 생존자에게 해지: 해지 = (연초유지 − 사망) × 해지율. 해약환급금 없음",
        "4) 다음 연초유지 = 연초유지 − 사망 − 해지. 마지막 해 생존자는 만기 소멸(지급 없음)",
        "5) 할인: 연초 현금흐름 (1+i)^−t, 연말 현금흐름 (1+i)^−(t+1)",
        "6) BEL = PV(보험금) + PV(사업비) − PV(보험료). 양수 = 부채",
        "",
        "보험료 P0는 고정 입력이다. Excel 안에서 수지상등으로 다시 구하면 사망률 오류가 보험료에도 반영돼 BEL이 0으로 남고 오류가 드러나지 않는다.",
        "α = (r − β) × ä(기준 가정) = 1.0184. 상품 설계 시 정한 초기비 계수로 보고 고정 입력했다. '입력' 시트에 기준 가정에서 다시 계산한 확인값이 있다.",
        "",
        "사망률: 통계청 완전생명표(남) 2025년(KOSIS DT_1B42). 연령 = 가입연령 + 경과연도(만 나이).",
        "해지율: 해지율 시트의 경과연도별 값(기준선 v1은 전 기간 5%, v2는 공시 곡선).",
    ]
    for i, s in enumerate(lines, 1):
        ws.cell(i, 1, s)
    ws["A1"].font = Font(bold=True, size=13)
    ws.column_dimensions["A"].width = 120

    # ---------------- 입력 ----------------
    wi = wb.create_sheet("입력")
    inputs = [
        ("보험금(원)", 100_000_000), ("가입연령", 40), ("보험기간(년)", n), ("할인율", 0.03),
        ("보험료 P0(원, 고정)", float(sc["P0"])), ("유지비율 β(보험료 대비)", 0.05),
        ("초기비 계수 α(보험료 배수, 고정)", float(sc["ALPHA"])), ("사업비 물가상승률 g", 0.0),
        ("사망률 배수", 1.0), ("평생 사업비율 r(α 확인용)", 0.15),
    ]
    wi["A1"], wi["B1"] = "항목", "값"
    wi["A1"].font = wi["B1"].font = HDR
    for r, (k, v) in enumerate(inputs, 2):
        wi.cell(r, 1, k); c = wi.cell(r, 2, v); c.fill = INP
    S, AGE, TERM, I, P, BETA, ALPHA, G, QM, R0 = (f"'입력'!$B${r}" for r in range(2, 12))
    wi["A13"] = "확인: 기준 가정의 ä로 다시 구한 α = (r−β)×ä"
    wi["A14"] = "확인: 고정 α와의 차이"
    wi.column_dimensions["A"].width = 42; wi.column_dimensions["B"].width = 22

    # ---------------- 생명표 ----------------
    wl = wb.create_sheet("생명표")
    wl.append(["연령", "사망확률(남)"])
    for a, qm in zip(lt["age"], lt["q_m"]):
        wl.append([int(a), float(qm)])
    last_lt = len(lt) + 1
    LT_RANGE = f"'생명표'!$A$2:$B${last_lt}"

    # ---------------- 해지율 ----------------
    ww = wb.create_sheet("해지율")
    ww.append(["경과연도", "해지율"])
    for t in range(n):
        ww.append([t, float(sc["W_VEC"][t]) if "W_VEC" in sc else 0.05]); ww.cell(t + 2, 2).fill = INP
    LP_RANGE = f"'해지율'!$A$2:$B${n + 1}"

    # ---------------- 현금흐름 ----------------
    wc = wb.create_sheet("현금흐름")
    cols = ["경과연도", "연령", "사망률", "해지율", "연초유지", "사망", "해지", "연말유지",
            "보험료", "유지비(β·P)", "초기비(α·P)", "보험금", "v_연초", "v_연말",
            "PV보험금", "PV보험료", "PV사업비", "순유출 현가", "평가시점 BEL(집단)", "평가시점 BEL(1건당)"]
    wc.append(cols)
    first, last = 2, n + 1
    age_ref = "B{r}+1" if inject else "B{r}"   # 오류 삽입: 사망률 참조 연령 한 살 밀림
    for t in range(n):
        r = t + 2
        wc.append([
            t,
            f"={AGE}+A{r}",
            f"=VLOOKUP({age_ref.format(r=r)},{LT_RANGE},2,FALSE)*{QM}",
            f"=VLOOKUP(A{r},{LP_RANGE},2,FALSE)",
            1 if t == 0 else f"=H{r - 1}",
            f"=E{r}*C{r}",
            f"=(E{r}-F{r})*D{r}",
            f"=E{r}-F{r}-G{r}",
            f"=E{r}*{P}",
            f"=E{r}*{BETA}*{P}*(1+{G})^A{r}",
            f"=IF(A{r}=0,{ALPHA}*{P},0)",
            f"=F{r}*{S}",
            f"=(1+{I})^(-A{r})",
            f"=(1+{I})^(-(A{r}+1))",
            f"=L{r}*N{r}",
            f"=I{r}*M{r}",
            f"=(J{r}+K{r})*M{r}",
            f"=O{r}+Q{r}-P{r}",
            f"=SUM(R{r}:R${last})*(1+{I})^A{r}",
            f"=S{r}/E{r}",
        ])
    tot = last + 2
    wc.cell(tot, 1, "합계")
    for col in "OPQR":
        wc[f"{col}{tot}"] = f"=SUM({col}{first}:{col}{last})"
    wc.cell(tot + 1, 1, "BEL = PV보험금 + PV사업비 − PV보험료")
    wc[f"R{tot + 1}"] = f"=O{tot}+Q{tot}-P{tot}"
    BEL_CELL = f"'현금흐름'!$R${tot + 1}"
    for c in wc[1]:
        c.font = HDR; c.alignment = Alignment(wrap_text=True)
    for i in range(1, len(cols) + 1):
        wc.column_dimensions[get_column_letter(i)].width = 14
    wc.freeze_panes = "C2"
    # α 확인: 기준 가정(해지 5%, 사망률 배수 1, g=0)일 때만 의미가 있다
    wi["B13"] = f"=({R0}-{BETA})*SUMPRODUCT('현금흐름'!E{first}:E{last},'현금흐름'!M{first}:M{last})"
    wi["B14"] = f"=B13-{ALPHA}"

    # ---------------- 손계산 (계획서 3쪽 1년 예제) ----------------
    wh = wb.create_sheet("손계산")
    rows = [
        ("1년 계약 예제 (계획서 3쪽)", None, None),
        ("사망보험금", 100_000_000, None), ("사망률", 0.001, None), ("할인율", 0.05, None),
        ("연초 보험료", 120_000, None), ("연초 사업비", 10_000, None),
        ("연말 예상 보험금", "=B2*B3", 100000),
        ("보험금 현가", "=B7/(1+B4)", 95238.0952380952),
        ("연초 순유출", "=B6-B5", -110000),
        ("BEL", "=B8+B9", -14761.9047619048),
    ]
    wh.append(["항목", "Excel 계산", "계획서 기준 결과", "차이"])
    for k, v, e in rows[1:]:
        wh.append([k, v, e])
    for r in range(7, 11):
        wh[f"D{r}"] = f"=B{r}-C{r}"
    for c in wh[1]:
        c.font = HDR
    wh.column_dimensions["A"].width = 22
    for col in "BCD":
        wh.column_dimensions[col].width = 18

    # ---------------- 대조 ----------------
    wd = wb.create_sheet("대조")
    items = [  # (항목, 현금흐름 열, Python 값 Series, 허용오차)
        ("사망률", "C", py_cf["사망률"], TOL_RATE),
        ("해지율", "D", py_cf["해지율"], TOL_RATE),
        ("연초유지", "E", py_cf["연초유지"], TOL_RATE),
        ("사망", "F", py_cf["사망"], TOL_RATE),
        ("해지", "G", py_cf["해지"], TOL_RATE),
        ("보험료", "I", py_cf["보험료"], TOL_AMT),
        ("보험금", "L", py_cf["보험금"], TOL_AMT),
        ("PV보험금", "O", py_cf["PV보험금"], TOL_AMT),
        ("PV보험료", "P", py_cf["PV보험료"], TOL_AMT),
        ("PV사업비", "Q", py_cf["PV사업비"], TOL_AMT),
        ("평가시점 BEL", "S", py_bel["BEL(집단)"], TOL_AMT),
    ]
    head = ["경과연도"]
    for name, *_ in items:
        head += [f"{name}\nExcel", f"{name}\nPython", f"{name}\n차이"]
    head += ["초과 여부(1=허용오차 초과)", "처음 달라진 항목"]
    wd.append(head)
    flag_col = 1 + 3 * len(items) + 1
    for t in range(n):
        r = t + 2
        row = [t]
        for name, col, ser, tol in items:
            row += [f"='현금흐름'!{col}{r}", float(ser.iloc[t]), None]
        wd.append(row)
        conds = []
        for k, (name, col, ser, tol) in enumerate(items):
            ce = get_column_letter(2 + 3 * k); cp = get_column_letter(3 + 3 * k); cd = get_column_letter(4 + 3 * k)
            wd[f"{cd}{r}"] = f"={ce}{r}-{cp}{r}"
            wd[f"{cp}{r}"].fill = REF
            conds.append((f"ABS({cd}{r})>{tol}", name))
        fl = get_column_letter(flag_col)
        wd[f"{fl}{r}"] = "=IF(OR(" + ",".join(c for c, _ in conds) + "),1,0)"
        expr = '"-"'
        for c, name in reversed(conds):
            expr = f'IF({c},"{name}",{expr})'
        wd[f"{get_column_letter(flag_col + 1)}{r}"] = "=" + expr
    fl = get_column_letter(flag_col)
    s = n + 3
    summary = [
        ("판정", f'=IF(SUM({fl}2:{fl}{n + 1})=0,"일치","불일치")'),
        ("허용오차 초과 연도 수", f"=SUM({fl}2:{fl}{n + 1})"),
        ("처음 달라진 경과연도", f'=IFERROR(INDEX(A2:A{n + 1},MATCH(1,{fl}2:{fl}{n + 1},0)),"없음")'),
        ("처음 달라진 항목", f'=IFERROR(INDEX({get_column_letter(flag_col + 1)}2:{get_column_letter(flag_col + 1)}{n + 1},MATCH(1,{fl}2:{fl}{n + 1},0)),"없음")'),
        ("Excel BEL(가입 시점)", f"={BEL_CELL}"),
        ("Python BEL(가입 시점)", float(sc["BEL_base"])),
        ("BEL 차이", f"=B{s + 4}-B{s + 5}"),
    ]
    for k, (name, f) in enumerate(summary):
        wd.cell(s + k, 1, name).font = HDR
        wd.cell(s + k, 2, f)
    amt_diff_cols = [get_column_letter(4 + 3 * k) for k, it in enumerate(items) if it[3] == TOL_AMT]
    wd.cell(s + 7, 1, "금액 차이 절댓값 합계(원)").font = HDR
    wd.cell(s + 7, 2, "=" + "+".join(f"SUMPRODUCT(ABS({c}2:{c}{n + 1}))" for c in amt_diff_cols))
    wd.cell(s + 8, 1, "금액 최대 절대 차이(원)").font = HDR
    wd.cell(s + 8, 2, "=MAX(" + ",".join(f"MAX({c}2:{c}{n + 1}),-MIN({c}2:{c}{n + 1})" for c in amt_diff_cols) + ")")
    wd.cell(s + 9, 1, f"허용오차: 금액 {TOL_AMT}원, 율·건수 {TOL_RATE}. 초록 셀 = Python 기준선 값(baseline/v1)")
    for c in wd[1]:
        c.font = HDR; c.alignment = Alignment(wrap_text=True)
    wd.column_dimensions["A"].width = 24
    wd.freeze_panes = "B2"
    wb.save(path)
    return {"summary_row": s, "amt_rows": (s + 7, s + 8)}


def recalc(path):
    """LibreOffice로 수식을 다시 계산해 결과값까지 저장한 xlsx로 바꾼다."""
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run(["soffice", "--headless", "--calc", "--convert-to", "xlsx:Calc MS Excel 2007 XML",
                            "--outdir", tmp, str(path)], capture_output=True, text=True, timeout=300)
        out = Path(tmp) / path.name
        if not out.exists():
            sys.exit("LibreOffice 재계산 실패: " + r.stderr[-300:])
        shutil.move(out, path)


def read_result(path, meta):
    wb = load_workbook(path, data_only=True)
    wd, wh = wb["대조"], wb["손계산"]
    s = meta["summary_row"]
    res = {wd.cell(s + k, 1).value: wd.cell(s + k, 2).value for k in range(9)}
    res["손계산 BEL"] = wh["B10"].value
    res["손계산 차이"] = wh["D10"].value
    res["α 확인 차이"] = wb["입력"]["B14"].value
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--inject", action="store_true", help="사망률 한 살 밀림 오류 파일도 생성·대조")
    a = ap.parse_args()
    ok = True
    targets = [("bel_check.xlsx", False)] + ([("bel_check_오류삽입_사망률연령.xlsx", True)] if a.inject else [])
    report = []
    for name, inj in targets:
        OUT.mkdir(exist_ok=True)
        p = OUT / name
        meta = build(p, inject=inj)
        recalc(p)
        res = read_result(p, meta)
        print(f"\n[{name}]")
        for k, v in res.items():
            print(f"  {k}: {v}")
        report.append({"파일": name, "오류 삽입": "사망률 참조 연령 +1" if inj else "없음", **res})
        if not inj:
            ok &= res["판정"] == "일치" and abs(res["손계산 차이"]) < 0.005 and abs(res["α 확인 차이"]) < 1e-9
        else:
            ok &= res["판정"] == "불일치" and res["처음 달라진 항목"] == "사망률"   # 오류가 탐지돼야 정상
    pd.DataFrame(report).to_csv(OUT / "step2_result.csv", index=False, encoding="utf-8-sig")
    print("\n2단계 판정:", "통과" if ok else "실패")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
