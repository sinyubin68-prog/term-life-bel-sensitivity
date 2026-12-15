"""생명보험협회 공시실(pub.insure.or.kr)의 회사별 2분기 경영공시 PDF에서 계약유지율과 효력상실 및 해약률을 추출한다.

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
CSV = HERE / "input_klia_persistency_2026Q2.csv"
LIST_URL = "https://pub.insure.or.kr/mngtDis/mngtDis/list.do"
UA = {"User-Agent": "Mozilla/5.0"}


def check(m):
    """검산: 공시표의 세 번째 숫자는 증감(올해 - 전년)이다. 이를 만족하지 않는 행은 다른 표(채널별 등)에서 잘못 집은 값이라 버린다."""
    return abs(float(m[0]) - float(m[1]) - float(m[2])) < 0.0151


def fetch(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120).read()


def refresh():
    html = fetch(LIST_URL).decode("utf-8", "ignore")
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for name, rest in re.findall(r"<tr>\s*<td>([^<]+)</td>(.*?)</tr>", html, re.S):
            ids = re.findall(r"fn_fileDown\('(\d+)','(\d+)'\)", rest)
            if len(ids) < 2:
                continue
            no, seq = ids[1]                                   # 두 번째 = 2분기
            pdf = Path(tmp) / f"{no}.pdf"
            pdf.write_bytes(fetch(f"https://pub.insure.or.kr/FileDown.do?fileNo={no}&seq={seq}"))
            txt = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True).stdout
            name = name.strip()
            m2 = re.search(r"효력상실\s*및\s*해약률\s*\S*\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)", txt)
            if m2 and check(m2.groups()):
                rows.append({"회사": name, "회차": 0, "2026-06": float(m2.group(1)), "2025-06": float(m2.group(2)), "파일번호": no})
            for k in (13, 25, 37, 49, 61, 73, 85):
                ms = [m for m in re.findall(rf"(?<!\d){k}회차\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)", txt) if check(m)]
                if ms:
                    rows.append({"회사": name, "회차": k, "2026-06": float(ms[0][0]), "2025-06": float(ms[0][1]), "파일번호": no})
    pd.DataFrame(rows).to_csv(CSV, index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    if "--refresh" in sys.argv or not CSV.exists():
        refresh()
    print(pd.read_csv(CSV, encoding="utf-8-sig").groupby("회차").size().rename("회사수").to_string())
