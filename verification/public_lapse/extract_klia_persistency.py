"""생명보험협회 공시실(pub.insure.or.kr)의 회사별 2분기 경영공시 PDF(2024·2025·2026년)에서 계약유지율과 효력상실 및 해약률을 추출한다.

  python verification/public_lapse/extract_klia_persistency.py            (저장된 CSV가 있으면 그대로 사용, 없으면 내려받아 추출)
  python verification/public_lapse/extract_klia_persistency.py --refresh  (공시실에서 다시 내려받음; pdftotext 필요)

공시의 '1-2. 주요 경영효율 지표' 표: 계약유지율 13·25·37·49·61·73·85회차(당반기, 전년 동기)와 효력상실 및 해약률(반기 누적).
계약유지율 정의(공시 주석): 보험료 금액 기준(연납 환산 원수보험료), 회차별로 '이전 연도 동월 신계약액' 대비 현재 유지계약액.
검산에 실패한 행과 표 형식이 달라 읽지 못한 회사(이미지형 PDF 등)는 결과에서 빠지며, 빠진 회사를 추정하지 않는다.
"""
import json, re, subprocess, sys, tempfile, urllib.request
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
CSV = HERE / "input_klia_persistency_panel.csv"
OCR_CSV = HERE / "input_klia_ocr_manual.csv"        # 이미지형 PDF(동양·미래에셋 2026)를 OCR로 읽어 정리한 값(방법 열에 표시)
LIST_URL = "https://pub.insure.or.kr/mngtDis/mngtDis/list.do"
YEARS = (2024, 2025, 2026)
UA = {"User-Agent": "Mozilla/5.0"}


NUM = r"(\(?[+\-△▲]?\d+(?:\.\d+)?\)?)\s*%?\s*p?"


def _f(x):
    """공시 표기를 숫자로: '+1.5', '△2.23'(음수 표시), '90.29%' 모두 처리."""
    neg = x[0] in "-△▲(" 
    return -float(x.strip("()+-△▲")) if neg else float(x.strip("()+"))


def check(m):
    """검산: 공시표의 세 번째 숫자는 증감(올해 - 전년)이다. 이를 만족하지 않는 행은 다른 표(채널별 등)에서 잘못 집은 값이라 버린다.
    증감이 소수 첫째 자리까지만 적힌 공시는 허용오차를 0.051로 넓힌다."""
    a, b, c = (_f(x) for x in m)
    dec = len(m[2].strip("()").split(".")[1]) if "." in m[2] else 0
    return abs(a - b - c) < (0.0151 if dec >= 2 else 0.0551)


def parse(txt):
    """한 회사의 공시 텍스트에서 [(회차, 올해, 전년)]. 회차 0 = 효력상실 및 해약률."""
    out = []
    m2 = re.search(r"효력상실\s*및\s*해약률\s*\S*\s+" + NUM + r"\s+" + NUM + r"\s+" + NUM, txt)
    if m2 and check(m2.groups()):
        out.append((0, _f(m2.group(1)), _f(m2.group(2))))
    for k in (13, 25, 37, 49, 61, 73, 85):
        ms = [m for m in re.findall(rf"(?<![\d.]){k}\s*회차(?:\(주\d+\))?\s+" + NUM + r"\s+" + NUM + r"\s+" + NUM, txt) if check(m)]
        if ms:
            out.append((k, _f(ms[0][0]), _f(ms[0][1])))
    return out


def fetch(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120).read()


def refresh():
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for year in YEARS:
            html = fetch(f"{LIST_URL}?search_stdYear={year}").decode("utf-8", "ignore")
            for name, rest in re.findall(r"<tr>\s*<td>([^<]+)</td>(.*?)</tr>", html, re.S):
                ids = re.findall(r"fn_fileDown\('(\d+)','(\d+)'\)", rest)
                if len(ids) < 2:
                    continue
                no, seq = ids[1]                                   # 두 번째 = 2분기
                pdf = Path(tmp) / f"{year}_{no}.pdf"
                pdf.write_bytes(fetch(f"https://pub.insure.or.kr/FileDown.do?fileNo={no}&seq={seq}"))
                txt = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True).stdout
                for k, cur, prev in parse(txt):
                    rows.append({"연도": year, "회사": name.strip(), "회차": k, "당해": cur, "전년동기": prev, "파일번호": no, "방법": "텍스트"})
    df = pd.DataFrame(rows)
    if OCR_CSV.exists():
        df = pd.concat([df, pd.read_csv(OCR_CSV, encoding="utf-8-sig")], ignore_index=True)
    df.sort_values(["연도", "회사", "회차"]).to_csv(CSV, index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    if "--refresh" in sys.argv or not CSV.exists():
        refresh()
    print(pd.read_csv(CSV, encoding="utf-8-sig").groupby("회차").size().rename("회사수").to_string())
