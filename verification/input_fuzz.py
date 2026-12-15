"""입력 오류 전수 점검용 사례 모음.

열마다 잘못된 값(빈 값, 형식, 범위, 값 목록, 관계)을 모아 두고, 검증기의 입력 선별이 전부 제외하는지,
유효한 경계값은 제외하지 않는지, 중복(계약번호의 공백·대소문자 차이, 원천 행 번호 중복)을 잡는지 확인한다.

사례 형식: {"label", "rows": [행 dict, ...], "expect": ["accept" | "exclude", ...]} (행 순서대로)
"""
import numpy as np

BASE = {"source_row_id": 1, "policy_no": "P000001", "sex": "M", "age": 40, "term": 20, "pay_term": 20,
        "sum_assured": 100_000_000, "premium": 250_000.0}

BAD = {   # 열별로 반드시 제외돼야 하는 값
    "policy_no": [None, np.nan, "", "   "],
    "sex": ["X", "m", "f", " M", "남", "", "MF", 1, None],
    "age": [-1, 40.5, "forty", "40", np.inf, np.nan, None, 150, 1e9, True],
    "term": [0, -10, 12, 25, 10.5, "10", None, np.nan],
    "pay_term": [0, -1, 2.5, "5", None, np.nan, 99],
    "sum_assured": [0, -1, np.inf, np.nan, None, "1억", True],
    "premium": [0, -5, np.inf, np.nan, None, "abc", 1e18],
}


def _mod(**kw):
    r = dict(BASE); r.update(kw); return r


def cases():
    out = []

    def add(label, rows, expect):
        out.append({"label": label, "rows": rows, "expect": expect})

    for col, vals in BAD.items():
        for v in vals:
            add(f"{col}={v!r}", [_mod(**{col: v})], ["exclude"])
    # 열 사이 관계
    add("납입기간 > 보험기간(10년 계약에 11년)", [_mod(term=10, pay_term=11)], ["exclude"])
    add("보험료 > 가입금액", [_mod(premium=BASE["sum_assured"] + 1)], ["exclude"])
    add("생명표 범위 초과(92세, 10년: 도달 101세)", [_mod(age=92, term=10, pay_term=10)], ["exclude"])
    # 중복 (뒤의 행이 제외돼야 함)
    add("계약번호 완전 중복", [_mod(), _mod(source_row_id=2)], ["accept", "exclude"])
    add("계약번호 뒤에 공백 하나 더", [_mod(), _mod(source_row_id=2, policy_no="P000001 ")], ["accept", "exclude"])
    add("계약번호 소문자", [_mod(policy_no="ab0001"), _mod(source_row_id=2, policy_no="AB0001")], ["accept", "exclude"])
    add("원천 행 번호 중복(계약번호는 다름)", [_mod(), _mod(policy_no="P000002")], ["accept", "exclude"])
    # 유효한 경계값 (제외되면 안 됨)
    ok = [("가입연령 0세, 10년", _mod(age=0, term=10, pay_term=10)),
          ("도달연령 정확히 100세(91세, 10년)", _mod(age=91, term=10, pay_term=10)),
          ("도달연령 정확히 100세(81세, 20년)", _mod(age=81, term=20, pay_term=20)),
          ("여성", _mod(sex="F")),
          ("납입기간 1년", _mod(pay_term=1)),
          ("보험기간 10·15년", _mod(term=15, pay_term=15)),
          ("가입금액 1원, 보험료 0.01원", _mod(sum_assured=1, premium=0.01)),
          ("정수값 실수 표기(40.0세)", _mod(age=40.0, term=20.0, pay_term=20.0)),
          ("계약번호 앞뒤 공백(그 자체로는 유효)", _mod(policy_no=" P000001 ")),
          ("numpy 정수 입력", _mod(age=np.int64(40), term=np.int64(20), pay_term=np.int64(20)))]
    for label, row in ok:
        add("유효: " + label, [row], ["accept"])
    return out


def run(screen):
    """screen(rows: list[dict]) -> (제외 위치 집합, 오류 메시지 또는 None). 반환: 요약과 문제 사례 목록."""
    miss, false_ex, crash, n = [], [], [], 0
    for c in cases():
        n += 1
        try:
            excluded = screen(c["rows"])
        except Exception as e:                       # 형식이 이상한 값에서 멈추는 것도 문제로 센다
            crash.append((c["label"], f"{type(e).__name__}: {str(e)[:60]}"))
            continue
        for pos, want in enumerate(c["expect"]):
            got = "exclude" if pos in excluded else "accept"
            if want == "exclude" and got == "accept":
                miss.append(c["label"])
            elif want == "accept" and got == "exclude":
                false_ex.append(c["label"])
    return {"사례 수": n, "놓침(잘못된 입력을 받아들임)": len(miss), "오제외(유효한 입력을 제외)": len(false_ex), "멈춤": len(crash)}, miss, false_ex, crash
