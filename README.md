# BQ 분류 실험 (Level BFS)

청크 원문을 BQ 계층에 분류하는 실험 도구입니다. 한 레벨의 후보 전체를 **한 번의 LLM
호출**로 비교하고, 방향·기준 점수·상위 개수를 바꿔가며 결과를 비교합니다.

판정 근거는 `BQDOMAIN_NM` 하나입니다. 같은 레벨의 형제끼리 상대 비교하는 방식이라
"절대적으로 관련이 있는가"가 아니라 "이 중 무엇에 가장 가까운가"를 묻습니다.

## 구성

```text
setup.bat                   최초 1회 준비
run_console.bat             실험 콘솔 실행
run_batch.bat               배치 실행
main.py                     CLI 실행 (저장된 설정을 읽는다)
pipeline.test.json          입력 SELECT 와 결과 컬럼 매핑
prompts/                    판정 지시문 (UI 에서 편집)
data/run_settings.json      실행 설정 (UI 에서 편집, Git 제외)
data/hierarchy.json         계층 캐시 (Git 제외)
sql/                        입력 SELECT, 결과 DML, UI 조회, DDL
bq_tagging/
  hierarchy.py              PRTL_BQDOMAIN → 트리 조립, JSON 캐시
  bfs_tagger.py             레벨 BFS 분류 (순방향/역방향)
  prompts.py                템플릿 로딩, 자리표시자 검증, 렌더링
  experiment.py             실행 수명주기, 동시 처리, 집계
  run_config.py             실행 설정 저장·로딩
  llm_client.py             OpenAI 호환 클라이언트
  oracle_repository.py      청크·계층 조회, BQX_* 저장
  config.py, logging_config.py, pipeline_config.py, models.py
webapp/                     실험 콘솔 (FastAPI + 정적 SPA, 빌드 없음)
  compare.py                실행 간 결과 비교 계산
tests/                      외부 서비스 없는 단위 테스트
```

## 설치

Python 3.11 이상. Oracle Client 는 설치하지 않고 `python-oracledb` Thin 모드로
연결합니다.

```bash
python -m venv .venv && .venv\Scripts\activate && python -m pip install -r requirements.txt
```

```bash
copy .env.example .env
```

결과 테이블은 [sql/ddl/bqx_tables.sql](sql/ddl/bqx_tables.sql) 을 실제 스키마에 맞게
조정한 뒤 실행해 만듭니다.

## 분류 방식

한 레벨의 후보를 한 프롬프트에 넣고 **상위 N개만** 점수와 함께 받습니다. 전건을
채점시키면 출력 토큰이 후보 수에 비례해 늘고 그것이 그대로 실행 시간이 됩니다.

**순방향(FORWARD)** — 레벨 1 전체에서 시작해 생존자의 자식으로 내려갑니다. 호출 수는
트리 깊이입니다. 상위에서 잘못 버리면 그 아래가 통째로 사라집니다.

**역방향(BACKWARD)** — 최하위 레벨 전체에서 시작해 생존자의 부모로 올라갑니다.
각 단계의 후보는 `생존자의 부모` + `그 레벨에서 끝나는 종단 노드`라, 깊이가
불균일해도 얕은 가지가 누락되지 않습니다. 최종 결과는 **조상 체인이 판정된 모든
레벨에서 살아남은** 노드입니다. 상위 오판으로 서브트리가 날아가지 않습니다.

## 실행 설정

방향, 기준 점수, 상위 N, 배치 분할, 청크 범위, 계층 재생성 여부는 모두 **UI 에서
설정**하고 `data/run_settings.json` 에 저장됩니다. 실행 시점의 명령행 옵션이 아닙니다.

CLI 는 같은 파일을 읽으므로 UI 로 시작하든 명령행으로 시작하든 동작이 같습니다.
파일이 없으면 `.env` 의 `DEFAULT_*` 값을 씁니다.

```bash
python main.py
```

무엇으로 돌지 먼저 확인하려면:

```bash
python main.py --show
```

계층은 로컬 캐시를 씁니다. 설정에서 재생성을 켠 실행에서만 Oracle 을 조회합니다.

## 실험 콘솔

```bash
python -m uvicorn webapp.server:app --port 8000
```

| 탭 | 기능 |
|---|---|
| 실험 실행 | 설정 편집·저장, 실행, 진행률. 시작하면 현재 폼이 먼저 저장됩니다 |
| 결과 | 실행 선택 → 청크 목록 → 레벨별 진행과 판단 근거 |
| 비교 | 실행 두 개의 청크별 결과 차이, 설정 차이, 일치율 |
| 계층 | 생성된 트리 조회, 레벨별 노드 수, 재생성 |
| 프롬프트 | 지시문 편집, 자리표시자 검증, 기본값 되돌리기 |
| 스키마 | 입력 SELECT 와 컬럼 매핑 확인, 연결 테스트 |

## 프롬프트

지시문은 `prompts/level_judgment.txt` 이고, 없으면 `.default` 를 씁니다. 계층과
청크는 코드가 채우므로 편집으로 계약이 깨지지 않습니다 — 필수 자리표시자가 빠지면
저장이 거부됩니다.

자리표시자는 `{}` 가 아니라 `$` 문법입니다. 템플릿에 JSON 예시가 들어 있어 중괄호와
충돌하기 때문입니다.

| 자리표시자 | 내용 | 필수 |
|---|---|---|
| `$candidates` | 후보 목록 (key, nm, path) | ✅ |
| `$chunk` | 청크 원문 | ✅ |
| `$top_n` | 반환 상한 | ✅ |
| `$level` | 현재 레벨 | |
| `$direction` | top-down / bottom-up | |

## 결과 저장

실행(`RUN_ID`) 단위로 닫힙니다. 분류 중에는 다른 실행을 참조하지 않습니다.

비교 탭은 사후 조회입니다. 두 실행의 대상 청크가 다르면 일치율이 의미를 잃으므로,
한쪽에만 있는 청크 수를 먼저 경고하고 공통 청크에 대해서만 일치율을 계산합니다.
방향만 바꿔 비교하려면 두 실행에서 `청크 수`와 `특정 청크 ID`를 똑같이 두어야 합니다.

| 테이블 | 내용 |
|---|---|
| `BQX_RUN` | 실행 1건. 설정과 지시문 전문 스냅샷 |
| `BQX_RUN_CHUNK` | 청크별 최종 결과 |
| `BQX_RUN_LEVEL` | 레벨 호출 1건. 비교 대상 수, 토큰, 지연 |
| `BQX_RUN_CANDIDATE` | 레벨별로 반환된 후보와 점수·근거 |

`PROMPT_TEXT` 를 실행마다 통째로 저장합니다. 지시문을 고친 뒤에도 과거 실행이 어떤
문구로 나온 결과인지 확인할 수 있어야 하기 때문입니다.

`BQX_RUN_CANDIDATE` 에는 모델이 **반환한** 후보만 남습니다. 비교 대상이 몇 건이었는지는
`BQX_RUN_LEVEL.CANDIDATE_CNT` 로 확인합니다.

## 테스트

Oracle 과 LLM 을 Fake 로 교체하므로 접속정보 없이 실행됩니다.

```bash
python -m unittest discover -s tests -v
```
