"""5단계: 검증조서 생성기. 한 번 실행하면 모든 검증 도구를 순서대로 돌리고 실행 번호별 폴더에 검증조서를 남긴다.

  python verification/workpaper/run_workpaper.py                      # 기준선 v1 v2 v3 전부
  python verification/workpaper/run_workpaper.py --baselines v3        # 일부만
  python verification/workpaper/run_workpaper.py --note "가정 변경 후 재실행"

* 실행 번호 폴더(verification/workpaper/runs/RUN_날짜시각_커밋)를 새로 만들고, 이전 실행 폴더는 건드리지 않는다.
* 폴더에 남는 것: 검증조서.csv(한 행 = 한 검증), 실행정보.json(커밋·입력 해시·환경), 로그/*.log(각 도구의 전체 출력), 체크리스트.md(실행 결과로 채운 체크리스트).
* 판정은 각 도구의 종료 코드(0 = 통과)와 출력의 '판정' 줄에서 읽는다. 이 문서는 실행 사실을 기록할 뿐, 규칙의 타당성을 판정하지 않는다(CLAIMS.md 참고).
"""
import argparse, csv, hashlib, json, os, platform, re, subprocess, sys, time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()[:16]


def git(*a):
    return subprocess.run(["git", *a], capture_output=True, text=True, cwd=ROOT).stdout.strip()


def steps(base):
    """(검증 ID, 단계, 설명, 명령, 증거 파일)  — 기준선별."""
    v = ROOT / "verification"
    out = f"bulk_out" if base == "v1" else f"bulk_out_{base}"
    s4 = "step4_out" if base == "v1" else f"step4_out_{base}"
    x = "" if base == "v1" else base
    L = []
    if base == "v1":
        L.append(("B-1", "1단계", "기준선 v1 재현(원본 보존 확인)", [PY, "baseline/freeze_baseline.py"], "baseline/v1/manifest.json"))
    else:
        L.append(("B-1", "1단계", f"기준선 {base} 재생성 비교(저장값과 일치)", [PY, f"baseline/make_{base}.py"], f"baseline/{base}/manifest.json"))
    L += [
        ("S2-1", "2단계", "Excel 독립 재산출(정상 일치·오류 삽입 탐지)", [PY, "verification/build_excel.py", "--inject"], f"verification/{x}/step2_result.csv".replace("//", "/")),
        ("S3-1", "3단계", "대량 계약 입력 대사·계약별·집계 검증(100·10,000건)", [PY, "verification/bulk_validation.py", "--n", "100", "10000", "--seed", "20261215"], f"verification/{out}/step3_summary.csv"),
        ("S3-2", "3단계", "변이 시험(검증기의 탐지 범위·구조적 한계)", [PY, "verification/mutation_test.py"], f"verification/{out}/"),
        ("S3-3", "3단계", "한계 보완 시험 22개(입력 오류·크기·쏠림)", [PY, "verification/limit_tests.py"], f"verification/{out}/limit_tests.csv"),
        ("S4-1", "4단계", "가정 민감도·1년 변동 분해·대사(독립 재계산, parts() 대조)", [PY, "verification/step4_sensitivity.py"], f"verification/{s4}/"),
        ("S4-2", "4단계", "후방 재귀식 제3의 구현 대조", [PY, "verification/recursion_check.py"], "verification/recursion_check.py"),
        ("S4-4", "4단계 보강", "사망 이중계상 크기(범위)", [PY, "verification/step4d_death_double_count.py"], f"verification/{s4}/death_double_count_range.csv"),
        ("S4-5", "4단계 보강", "INCOS 정기보험 이탈 사유 실측과 이중계상 범위", [PY, "verification/step4e_incos_exit_reasons.py"], f"verification/{s4}/incos_exit_reasons.csv"),
    ]
    if base == "v1":
        L.append(("S4-3", "4단계 보강", "공개 자료 시나리오(국고채 곡선, 해지율 분포)", [PY, "verification/step4b_public_data.py"], "verification/step4_out/public_data_scenarios.csv"))
    if base in ("v1", "v2"):
        L.append(("S4-6", "4단계 보강", "경험생명표 사망률 시나리오(전 국민 표 기준선 대비)", [PY, "verification/step4c_kidi_mortality.py"], f"verification/{s4}/kidi_mortality_scenarios.csv"))
    return L


def verdict(text, rc):
    ls = [l.strip() for l in text.splitlines() if re.search(r"판정|\d+/\d+ 통과|재현 성공|일치$|불일치", l)]
    return (ls[-1] if ls else ""), ls[-3:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baselines", nargs="+", default=["v1", "v2", "v3"])
    ap.add_argument("--note", default="")
    a = ap.parse_args()
    now = datetime.now().strftime("%Y%m%d_%H%M%S")
    commit = git("rev-parse", "--short", "HEAD")
    dirty = bool(git("status", "--porcelain", "--", "verification", "baseline", "term_life_bel_sensitivity.ipynb"))
    run = ROOT / "verification" / "workpaper" / "runs" / f"RUN_{now}_{commit}"
    (run / "로그").mkdir(parents=True)
    info = {"실행번호": run.name, "실행일시": datetime.now().isoformat(timespec="seconds"), "커밋": git("rev-parse", "HEAD"), "작업폴더에 커밋 안 된 변경": dirty,
            "환경": {"python": platform.python_version(), "platform": platform.platform()}, "비고": a.note, "기준선": a.baselines,
            "코드 해시(앞 16자)": {p.name: sha(p) for p in sorted((ROOT / "verification").glob("*.py"))},
            "입력 해시(앞 16자)": {}}
    for b in a.baselines:
        for f in sorted((ROOT / "baseline" / b).glob("*")):
            if f.is_file():
                info["입력 해시(앞 16자)"][f"{b}/{f.name}"] = sha(f)
    for f in sorted((ROOT / "verification" / "public_incos").glob("*.xlsx")) + sorted((ROOT / "verification" / "public_lapse").glob("input_*.csv")) + sorted((ROOT / "verification" / "public_mortality").glob("*.csv")):
        info["입력 해시(앞 16자)"][str(f.relative_to(ROOT / "verification"))] = sha(f)
    jobs = []
    for b in a.baselines:
        jobs += [(b, *s) for s in steps(b)]
    jobs.append(("공통", "S4-7", "4단계 보강", "공시 해지율 추출값 검증(FISIS 대조·연도 간 대조)", [PY, "verification/public_lapse/same_cohort_hazard.py"], "verification/public_lapse/same_cohort_hazard.csv"))
    rows = []
    for b, cid, stage, desc, cmd, ev in jobs:
        env = dict(os.environ, BEL_BASELINE=(b if b != "공통" else "v2"), PYTHONWARNINGS="ignore")
        t0 = time.time()
        p = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT, env=env)
        dt = time.time() - t0
        log = run / "로그" / f"{b}_{cid}.log"
        log.write_text(p.stdout + ("\n[stderr]\n" + p.stderr if p.stderr.strip() else ""), encoding="utf-8")
        last, tail = verdict(p.stdout, p.returncode)
        res = "통과" if p.returncode == 0 else "실패"
        rows.append({"실행번호": run.name, "기준선": b, "검증ID": cid, "단계": stage, "검증 내용": desc, "판정": res, "종료코드": p.returncode,
                     "판정 근거(도구 출력의 판정 줄)": last or f"(판정 줄 없음, 종료코드 {p.returncode})", "소요(초)": round(dt, 1), "로그": str(log.relative_to(run)), "증거 파일": ev})
        print(f"[{b}] {cid} {desc}: {res} ({dt:.0f}s) {last}")
    with open(run / "검증조서.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    json.dump(info, open(run / "실행정보.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    ok = all(r["판정"] == "통과" for r in rows)
    n = len(rows)
    chk = f"""# 재실행 체크리스트 ({run.name})
- [{'x' if any(r['검증ID']=='B-1' and r['판정']=='통과' for r in rows) else ' '}] 기준 입력으로 기준선을 먼저 재현했다(B-1).
- [{'x' if ok else ' '}] 모든 검증 {n}건이 통과했다(검증조서.csv). 실패가 있으면 실패 행의 로그를 확인한다.
- [{' ' if dirty else 'x'}] 작업 폴더에 커밋되지 않은 변경이 없었다(있으면 실행정보.json에 표시됨: {dirty}).
- [x] 이 실행 폴더는 새로 만들었고 이전 실행 폴더는 변경하지 않았다.
- [ ] 변경 대상 목록을 미리 정했고 대상 밖에서 달라진 계약을 따로 확인했다 → 4단계 대사(미설명 차이)에서 수행, 이 조서는 결과만 기록.
- [ ] 신규 입력 오류와 산식 오류를 구분하고 수정 후 같은 사례를 다시 실행했다 → 사람이 판단. 발견 사항은 ../발견사항.csv에 기록.

이 조서는 **구현이 서로 일치하는지**를 기록한다. 규칙·가정의 타당성은 `verification/CLAIMS.md` 범위 안에서만 말할 수 있다.
"""
    (run / "체크리스트.md").write_text(chk, encoding="utf-8")
    print(f"\n검증조서 {n}건: {'전부 통과' if ok else '실패 있음'} -> {run.relative_to(ROOT)}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
