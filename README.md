# BQ Tagging Batch

Milvus의 청크 원문을 읽고 Oracle의 BQ 계층을 OpenAI 호환 LLM으로 DFS 탐색한 뒤,
정규화된 태깅 결과를 Oracle에 저장하는 작은 Python 배치 프로그램입니다.

## 구성

```text
main.py                     CLI 및 객체 연결
schema.example.json         물리 스키마/테이블/컬럼 매핑
SCHEMA_MAPPING.md           매핑 파일 작성 방법
sample_data/                가상 청크/BQ/결과 예시
bq_tagging/
  config.py                 환경변수 로드/검증
  schema_config.py          JSON 스키마 매핑 검증
  models.py                 데이터 모델
  bq_tree.py                BQ 트리 구성/검증
  llm_client.py, prompts.py LLM 호출/프롬프트
  dfs_tagger.py             DFS 분류
  milvus_reader.py          Milvus 순차 조회
  oracle_repository.py      Oracle 조회/저장
  local_data.py             로컬 JSON/JSONL 데이터 로더
  batch_runner.py           동시 처리/집계
  logging_config.py         콘솔/회전 파일 로그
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

물리 데이터 구조는 `.env`가 아니라 `SCHEMA_CONFIG_PATH`가 가리키는 JSON 파일에서
설정합니다. [SCHEMA_MAPPING.md](SCHEMA_MAPPING.md)에 필드별 설명이 있습니다.

```dotenv
SCHEMA_CONFIG_PATH=./schema.production.json
```

`schema.example.json`을 복사하여 다음을 실제 환경에 맞춥니다.

- Milvus Collection, 청크 ID·원문·문서 ID·추가 메타데이터 필드
- Oracle Schema/Owner와 BQ 원천 테이블
- 결과 테이블 및 테이블별 컬럼
- 활성 BQ와 미삭제 Keyword의 실제 코드값
- 선택적 BQ 질문·설명·포함·제외 기준 컬럼

이 초안은 다음 논리 결과 구조를 기준으로 DML만 실행하며 DDL, 인덱스, 시퀀스
생성은 하지 않습니다.

- 요약: `CHUNK_ID`, `TAGGING_STATUS`, `LLM_CALL_COUNT`, `TAGGED_AT`, `ERROR_MESSAGE`
- BQ 상세: `CHUNK_ID`, `BQDOMAIN_KEY`, 이름, leaf 이름, 관련도, Lv1 Key/이름
- Keyword: `CHUNK_ID`, `BQDOMAIN_KEY`, Keyword SEQNO/이름
- 배치 로그: `BATCH_ID`, `STARTED_AT`, `FINISHED_AT`, `SUMMARY_JSON`

Schema, Collection, Table, Column명은 시작 시 `^[A-Za-z][A-Za-z0-9_$#]*$`
형식으로 검증합니다. 데이터 값은 모두 Oracle bind 변수로 전달됩니다.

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

아래 이름은 `schema.example.json` 기준이므로 실제 스키마에 맞게 변경합니다.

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

동일 `CHUNK_ID` 재실행 시 상세/Keyword 행은 현재 결과로 교체되고 요약 행은
`MERGE`됩니다. 각 청크 저장은 하나의 트랜잭션이며 실패 시 해당 트랜잭션만
롤백됩니다.
