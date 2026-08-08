# BQ Tagging Batch

Oracle의 청크 원문(또는 선택적으로 Milvus)을 읽고, Oracle의 BQ 종단 경로 전체를 OpenAI 호환
LLM에 한 번에 제시해 상위 후보를 고른 뒤 확정하고, 정규화된 태깅 결과를 Oracle에 저장하는
작은 Python 배치 프로그램입니다. 청크 하나당 LLM 호출은 선별 1회 + 확정 1회입니다.

다른 환경이나 Codex에서 작업을 이어갈 때는 [CODEX_HANDOFF.md](CODEX_HANDOFF.md)를
먼저 읽습니다. 기존 대화에서 확정된 설계, 검증 결과와 남은 작업이 정리되어 있습니다.

## 구성

```text
main.py                     CLI 및 객체 연결
pipeline.example.json       Word 기준 Oracle 청크 + Oracle BQ/출력 구성
pipeline.test.json          제공된 실제 스키마 기준 테스트 실행 구성
pipeline.oracle-chunks.example.json  Oracle 청크 입력 구성 예시
pipeline.milvus.example.json         선택적 Milvus 청크 입력 구성 예시
PIPELINE_CONFIG.md          외부 SELECT/DML 및 bind 계약
sql/                        입력 SELECT와 출력 DML
sample_data/                가상 청크/BQ/결과 예시
bq_tagging/
  config.py                 환경변수 로드/검증
  pipeline_config.py        Pipeline JSON과 SQL 안전 검증
  models.py                 데이터 모델
  bq_tree.py                로컬 샘플 계층 평탄화(운영 경로는 사용하지 않음)
  llm_client.py, prompts.py LLM 호출/프롬프트
  flat_tagger.py            선별 1회 + 확정 1회 분류
  milvus_reader.py          Milvus 순차 조회
  oracle_repository.py      Oracle 조회/저장
  local_data.py             로컬 JSON/JSONL 데이터 로더
  batch_runner.py           동시 처리/집계
  logging_config.py         콘솔/회전 파일 로그
ui/                         리뷰 UI (FastAPI + 정적 JS, 빌드 없음)
  server.py                 조회/리뷰 API
  signals.py                의심 신호 판정
  sql/                      UI 조회 SQL
  static/                   index.html, app.js, app.css
tests/                      외부 서비스 없는 단위 테스트
```

## 설치

Python 3.11 이상을 사용합니다. Oracle Client는 설치하지 않으며 `python-oracledb`
Thin 모드로 연결합니다.

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
python -m pip install -r requirements.txt
```

## 환경변수

`.env.example`을 `.env`로 복사하고 접속정보와 모델을 입력합니다. 비밀값은 저장소에
커밋하지 않습니다.

```bash
copy .env.example .env
```

입력과 출력의 물리 구조는 `.env`가 아니라 `PIPELINE_CONFIG_PATH`가 가리키는 JSON과
별도 SQL 파일에서 설정합니다. [PIPELINE_CONFIG.md](PIPELINE_CONFIG.md)에 입력 컬럼
매핑과 출력 bind 계약이 있습니다.

```dotenv
PIPELINE_CONFIG_PATH=./pipeline.test.json
```

현재 제공된 스키마로 테스트할 때는 `pipeline.test.json`과 `sql/`을 그대로 사용합니다.
다른 환경에 적용할 때만 복사본을 만들고 실제 구조에 맞춥니다. Python 코드에는 물리
테이블명, 컬럼명 또는 SELECT/DML을 추가하지 않습니다.

- Milvus Collection, filter, 청크 ID·원문·메타데이터 필드
- 또는 Oracle 청크 SELECT와 결과 컬럼 매핑
- Oracle BQ/Keyword SELECT, bind 값, 결과 컬럼 매핑
- 결과 테이블의 INSERT·UPDATE·DELETE·MERGE SQL과 실행 순서

코드는 `TagResponse`를 다음 논리 행 소스로 변환하고, Pipeline에 정의한 DML에
필요한 bind만 전달합니다.

- 요약: 상태, BQ/Lv1 목록, Keyword/상세 JSON, 건수, LLM 호출·재시도, 완료 시각, 오류
- BQ 후보: 선별된 경로마다 순위, 선별/확정 점수, 채택 여부, 탈락 사유, 근거
- BQ 상세: `CHUNK_ID`, `BQDOMAIN_KEY`, 이름, leaf 이름, 관련도, Lv1 Key/이름
- Keyword: `CHUNK_ID`, `BQDOMAIN_KEY`, Keyword SEQNO/이름
- LLM 호출: 모델, 노드, 깊이, 토큰, latency, 상태, 점수, 오류
- 배치 로그: `BATCH_ID`, `STARTED_AT`, `FINISHED_AT`, `SUMMARY_JSON`

실행용 외부 설정은 `ING_DOCUMENT_CHUNKS`와 `MIP_*` 결과 테이블을 사용합니다.
실제 스키마가 다르면 Pipeline JSON의 SELECT 결과 매핑과 `sql/`만 교체합니다.

입력 SQL은 `SELECT/WITH`, 출력 SQL은 `INSERT/UPDATE/DELETE/MERGE`만 허용합니다.
DDL과 다중 문장은 거부합니다.

## 가상 데이터

실제 데이터가 확정되기 전 검토할 수 있도록 시장 센싱 예시를 제공합니다.

- `sample_data/chunks.jsonl`: 원문 청크 5건
- `sample_data/bq_taxonomy.json`: 질문·설명·분류 기준·Keyword를 가진 BQ 계층
- `sample_data/tag_response.example.json`: 논리 출력 예시

외부 서비스 없이 파일 형식과 BQ 트리를 검증할 수 있습니다.

```bash
python -m bq_tagging.local_data --chunks sample_data/chunks.jsonl --bq sample_data/bq_taxonomy.json
```

가상 데이터는 구조 검증용이며, 예시 결과의 점수는 실제 LLM이 산출한 값이 아닙니다.

## 실행

```bash
python main.py
python main.py --limit 1000
python main.py --chunk-id CHUNK_001
```

빈 문자열 또는 `MIN_CHUNK_TEXT_LENGTH` 미만의 청크는 LLM을 호출하지 않고
`UNTAGGED`로 저장합니다. Milvus에서는 지정한 ID, 원문, 선택적 문서 ID 필드만
조회하므로 벡터 필드는 로드하지 않습니다.

## Ollama 로컬 LLM 테스트

Ollama의 OpenAI 호환 API를 사용하므로 애플리케이션 코드는 사내 OpenAI 호환 LLM과
공유합니다. 로컬 설정 예시는 `.env.ollama.example`에 있습니다.

```bash
copy .env.ollama.example .env
python -m bq_tagging.llm_smoke_test --chunk-id CHUNK_001
```

전체 가상 청크를 순차 실행하고 결과를 JSONL로 저장할 수 있습니다.

```bash
python -m bq_tagging.llm_smoke_test --all --output outputs/ollama_results.jsonl
```

`outputs/`는 Git에서 제외됩니다. JSONL은 한 줄에 청크 하나의 `TagResponse`를
기록하므로 대량 결과도 한 번에 메모리에 다시 읽을 필요가 없습니다.

VS Code에서는 `.vscode/launch.json`의 `Ollama - 전체 청크 로그`를 선택하고 F5를
누르면 Integrated Terminal에서 원문 미리보기, 후보 선별 점수, 최종 BQ/Keyword,
처리시간이 한 줄씩 출력됩니다. 분류가 끝나면 최종 Top-N에 포함된 경로만
`최종 선택 경로 | paths=ROOT > ... > LEAF` 형식으로 요약됩니다. 복수 경로는 `||`로
구분되고 선택 결과가 없으면 `NONE`으로 표시됩니다. 긴 전체 JSON은 `--output` 사용 시
콘솔에서 생략됩니다.

현재 로컬 예시는 다음 값을 사용합니다.

```dotenv
OPENAI_BASE_URL=http://127.0.0.1:11434/v1
OPENAI_API_KEY=ollama
LLM_MODEL_INTERMEDIATE=qwen3.5:4b-q8_0
LLM_MODEL_LEAF=qwen3.5:4b-q8_0
LLM_REASONING_EFFORT=none
```

Qwen 3.5는 기본 추론 과정이 출력 토큰을 사용할 수 있으므로 로컬 테스트에서는
`LLM_REASONING_EFFORT=none`으로 JSON 응답만 생성합니다. 사내 서버가 이 매개변수를
지원하지 않으면 값을 비워 요청에서 제외합니다.

사내 LLM으로 전환할 때는 URL, Key, 중간/최종 모델명과 필요 시 reasoning 설정만
변경합니다. 나머지 분류와 프롬프트 코드는 동일하게 사용합니다. `.env`는 Git에서
제외되며 `.env.ollama.example`만 공유합니다.

로컬 4B 모델은 연결 및 분류 흐름 확인에는 적합하지만, 유사 Keyword를 과잉 선택할 수
있습니다. 실제 품질 평가는 업무 담당자가 확정한 BQ 설명, 포함·제외 기준, 정답 데이터로
별도 수행해야 합니다. 스모크 테스트 성공은 분류 정확도 보장을 의미하지 않습니다.

## 테스트

테스트는 Milvus, Oracle, LLM을 Fake로 교체하므로 접속정보 없이 실행됩니다.

```bash
python -m unittest discover -s tests -v
# 또는
pytest -q
```

## 로그

기본적으로 JSON 로그가 콘솔과 `logs/bq_tagging.log`에 기록됩니다. 파일은
`LOG_MAX_BYTES`, `LOG_BACKUP_COUNT` 설정에 따라 회전합니다. 청크 원문과 LLM 전체
응답은 기본적으로 남기지 않습니다.

## 저장 결과 확인 예시

아래 이름은 `sql/` 예시 파일 기준이므로 실제 스키마에 맞게 변경합니다.

```sql
SELECT *
  FROM MIP_CHUNK_TAG_SUMMARY
 WHERE CHUNK_ID = 'CHUNK_001';

SELECT b.*, k.BQDOMAIN_KEYWORD_SEQNO, k.BQDOMAIN_KEYWORD_NM
  FROM MIP_CHUNK_BQ_TAG b
  LEFT JOIN MIP_CHUNK_TARGET_KEYWORD k
    ON k.CHUNK_ID = b.CHUNK_ID
   AND k.BQDOMAIN_KEY = b.BQDOMAIN_KEY
 WHERE b.CHUNK_ID = 'CHUNK_001';
```

위 조회는 청크의 모든 배치 결과를 함께 반환하므로 특정 실행만 보려면 `BATCH_ID`를
함께 겁니다. 같은 배치 안에서 청크를 재시도하면 그 배치의 행만 교체됩니다. 각 청크
저장은 하나의 트랜잭션이며 실패 시 해당 트랜잭션만 롤백됩니다.

## 태깅 근거

확정 호출은 관련도 점수와 함께 판단 근거를 반환합니다.

- `evidence`: 청크 원문에서 **그대로 발췌한** 구절. `MAX_EVIDENCE_PER_BQ`개,
  각 `MAX_EVIDENCE_CHARS`자까지 남깁니다.
- `rationale`: 점수 판단 이유 한 문장.
- `evidence_verified`: 발췌 구절이 실제로 원문에 있는지 대조한 결과.

자유서술 이유만으로는 사후 창작인지 확인할 수 없으므로 원문 발췌를 함께 받고,
공백을 정규화한 뒤 원문 포함 여부를 검사합니다. 하나라도 원문에 없으면
`evidence_verified=false`와 함께 `근거 미검증` 경고 로그를 남깁니다. 이 비율이
모델 품질 감시 지표가 됩니다.

세 값은 `BQTagDetail`에 담겨 `MIP_CHUNK_TAG_SUMMARY.BQ_TAG_DETAILS` CLOB에
저장되므로 **테이블 변경이 필요하지 않습니다.**

```sql
SELECT CHUNK_ID, BQ_TAG_DETAILS
  FROM MIP_CHUNK_TAG_SUMMARY
 WHERE CHUNK_ID = 'CHUNK_001';
```

전용 컬럼으로 조회하려면 `MIP_CHUNK_BQ_TAG`에 컬럼을 추가하고
`sql/insert_bq_tag.sql`의 bind와 `_tag_rows`의 `detail_rows`에 항목을 더합니다.

선별 호출은 근거를 요구하지 않습니다. 전체 후보를 한 번에 제시하는 호출이라
후보마다 근거를 생성시키면 출력 토큰이 후보 수에 비례해 늘고, 그것이 그대로 배치
시간이 되기 때문입니다. 근거는 후보가 몇 건으로 줄어든 확정 호출에서만 받습니다.

## 실행 근거 추적

`MIP_BQ_TAGGING_LOG`에 LLM 호출 단위로 노드, 깊이, 결과 상태, 점수가 남습니다.
`NODE_TYPE`은 선별 호출이 `SELECT`, 확정 호출이 `CONFIRM`입니다.
`RESULT_STATUS='PRUNED'` 행은 통과한 후보가 하나도 없었던 호출입니다.

```sql
SELECT NODE_DEPTH, NODE_TYPE, NODE_BQDOMAIN_KEY, RESULT_STATUS,
       RELEVANCE_SCORE, LLM_MODEL, LATENCY_MS
  FROM MIP_BQ_TAGGING_LOG
 WHERE CHUNK_ID = 'CHUNK_001'
 ORDER BY NODE_DEPTH, LOG_SEQ;
```

호출당 한 행이므로 `NODE_BQDOMAIN_KEY`는 비어 있고 `RELEVANCE_SCORE`는 그 호출에서
채택된 최고 점수입니다. 후보별 점수는 `logs/bq_tagging.log`의 `후보 선별` 라인에서
확인합니다. 조사 시에는 아래를 켜고 청크 하나만 재실행합니다.

```dotenv
LOG_LEVEL=DEBUG
LOG_INCLUDE_CHUNK_TEXT=true
LOG_INCLUDE_LLM_RESPONSE=true
```

원문이 로그로 남으므로 운영에서는 켜지 않습니다.

## 배치 스냅샷

결과는 실행 단위(`BATCH_ID`)로 닫힙니다. 배치마다 대상 청크 모수가 달라질 수 있어
배치 간 결과를 참조하거나 비교하지 않습니다. 같은 청크를 다시 실행하면 이전 배치를
덮어쓰지 않고 새 배치 행이 쌓입니다. DELETE는 `CHUNK_ID`와 `BATCH_ID`를 함께 걸어
같은 배치 안의 재시도만 정리합니다.

필요한 DDL은 [sql/ddl/mip_tables.sql](sql/ddl/mip_tables.sql)에 있습니다. 파이프라인이
읽는 파일이 아니므로 실제 스키마에 맞게 조정한 뒤 직접 실행합니다.

## 리뷰 UI

태깅이 틀린 것 같은 청크만 모아 보고 원인을 찾는 도구입니다. 전수 라벨링이나 자동
보정이 아닙니다 — 판정 기준이 확정되지 않은 단계에서 사람 평가로 임계값을 자동
조정하면 잘못된 기준이 고착되기 때문입니다.

```bash
python -m uvicorn ui.server:app --port 8000
```

`http://localhost:8000` 에서 배치를 고르면 의심 청크가 먼저 나옵니다. 행을 누르면
원문과 후보 5건이 그 자리에서 펼쳐지고, 근거로 인용된 구절이 원문에 하이라이트됩니다.
원문 대조에 실패한 인용은 다른 색으로 표시됩니다.

의심 신호는 [ui/signals.py](ui/signals.py)에서 계산하며 사람 라벨 없이 첫 실행부터
동작합니다.

| 신호 | 조건 |
|---|---|
| 근거 미검증 | 채택됐는데 인용이 원문에 없음 |
| 확정 누락 | 확정 호출이 후보를 아예 언급하지 않음 |
| 점수 경계 | 확정 점수가 0.50~0.60 |
| 선별↔확정 괴리 | 선별 점수가 확정보다 0.30 이상 높음 |
| 과소 태깅 | 채택 0건인데 선별 최고 점수가 0.70 이상 |

신호는 **검토 우선순위일 뿐 판정이 아닙니다.** 신호에 걸리지 않는 오답은 못 잡으므로,
주기적으로 무작위 표본도 함께 확인해야 합니다.

리뷰 결과(`MIP_CHUNK_TAG_REVIEW`)는 배치 스코프이며 다음 배치로 넘어가지 않습니다.
용도는 오답을 모아 BQ 정의·임계값·프롬프트 중 무엇을 고칠지 정하는 것입니다.
