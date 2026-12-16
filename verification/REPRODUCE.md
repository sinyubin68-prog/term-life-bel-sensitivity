# 재실행 안내서 (제3자가 같은 입력으로 결과를 재현하기)

## 준비
```bash
git clone https://github.com/sinyubin68-prog/term-life-bel-sensitivity
cd term-life-bel-sensitivity
git checkout claude/step4-sensitivity      # 확장 작업이 있는 브랜치 (main에는 아직 없음)
pip install -r requirements.txt
sudo apt-get install -y libreoffice-calc poppler-utils   # Excel 재계산(2단계), PDF 추출(--refresh 때만)
```
Python 3.13 기준으로 실행했다. 인터넷 없이도 돈다(입력은 `baseline/`·`verification/public_*`에 저장돼 있다). 단, `step4b_public_data.py --refresh`와 `extract_klia_persistency.py --refresh`만 외부 사이트에 접속한다.

## 한 번에 실행하고 검증조서 만들기
```bash
python verification/workpaper/run_workpaper.py            # 기준선 v1 v2 v3 전부, 약 4분
python verification/workpaper/run_workpaper.py --baselines v3 --note "가정 변경 후 재실행"
```
`verification/workpaper/runs/RUN_날짜시각_커밋/`이 새로 생기고 이전 실행 폴더는 그대로 남는다.
- `검증조서.csv`: 한 행 = 한 검증(기준선, 검증 ID, 판정, 판정 근거, 소요 시간, 로그 파일)
- `실행정보.json`: 커밋, 코드·입력 파일 해시, 환경
- `로그/`: 각 도구의 전체 출력
- `체크리스트.md`: 실행 결과로 채운 체크리스트

## 기준선
| 기준선 | 내용 | 재생성 |
|---|---|---|
| v1 | 원본(사망률 전 국민 표, 해지율 5% 고정) | `python baseline/freeze_baseline.py` |
| v2 | v1에서 해지율만 공시 곡선으로 교체, α·보험료 재산출 | `python baseline/make_v2.py` |
| v3 | v2에서 사망률만 보험개발원 경험생명표로 교체, α·보험료 재산출 | `python baseline/make_v3.py` |
각 도구는 환경변수 `BEL_BASELINE`(v1·v2·v3)으로 기준선을 고른다. 결과 폴더는 `*_v2`, `*_v3`처럼 구분된다.

## 입력을 바꿨을 때
- 계약 파일: 지금은 가상 계약을 생성해 검증한다(`--n`, `--seed`). 외부 계약 파일을 읽는 명령줄 옵션은 아직 없다(함수 `validate()`는 열 policy_no, sex, age, term, pay_term, sum_assured, premium를 받는 구조라 확장은 가능하다).
- INCOS 파일을 추가하면 `step4e`가 같은 폴더의 `input_incos_contract_performance_*.xlsx`를 모두 읽는다(단위 '건'·'천건' 자동 처리).
- 생보협회 공시를 새로 받으려면 `python verification/public_lapse/extract_klia_persistency.py --refresh`.

## 판정 기준 (실행 전에 정함)
- 계약번호·건수는 정확히 일치해야 한다.
- 계약별 BEL 절대 차이 0.01원 이내(정상 계산 잡음 1.5e-8원을 측정해 정함), 율 1e-9, 집계 칸 0.001원.
- 총액이 상쇄되지 않도록 차액 절댓값 합과 최대 차이도 본다.

## 이 조서가 말해 주지 않는 것
구현이 서로 일치하는지를 기록한다. 규칙과 가정이 맞는지는 `CLAIMS.md` 범위 안에서만 말할 수 있다.
