# 외부 입력·출력 파이프라인 설정

`pipeline.test.json`은 제공된 실제 스키마 기준 데이터 원천, SELECT 결과 매핑, 출력 SQL
작업을 정의합니다. `pipeline.example.json`은 동일 구조를 설명하는 템플릿입니다.

Python 코드는 물리 테이블명과 컬럼명을 알지 못합니다. 입력 테이블/컬럼/조인/필터는
외부 SELECT SQL과 `columns` 매핑이 결정하고, 출력 테이블/컬럼/Sequence는 외부 DML이
결정합니다. 실제 스키마가 바뀌어도 논리 데이터 계약이 같으면 Python 수정은 필요 없습니다.

```dotenv
PIPELINE_CONFIG_PATH=./pipeline.test.json
```

모든 SQL 경로는 Pipeline JSON 파일이 있는 디렉터리를 기준으로 계산되며 그 디렉터리
밖의 파일은 읽을 수 없습니다.

## 청크 입력

`sources.chunks.type`은 `milvus` 또는 `oracle_sql`입니다.

Milvus 입력은 Collection, filter, Scalar 필드를 외부에서 지정합니다. 벡터 필드는
매핑하지 않습니다.

```json
{
  "type": "milvus",
  "collection": "CHUNK_COLLECTION",
  "query_filter": "",
  "fields": {
    "chunk_id": "chunk_id",
    "text": "content",
    "document_id": "doc_id",
    "metadata": {"title": "title"}
  }
}
```

Oracle 청크 입력은 SELECT 파일과 반환 컬럼 매핑을 지정합니다. 전체 예시는
실행 구성은 `pipeline.test.json`과 `sql/select_chunks.sql`에 있습니다.
`--chunk-id`와 `--limit`을 사용하려면 SQL에 각각 `chunk_id_bind`, `limit_bind`와 같은
bind가 있어야 합니다.

## BQ 입력

`sources.bq.sql_file`의 SELECT는 BQ와 Keyword가 결합된 평면 행을 반환합니다. 같은
BQ가 Keyword 수만큼 반복되는 것은 허용되며, BQ 기본 정보는 반복 행에서 일치해야 합니다.

`columns`는 SELECT 결과 컬럼명 또는 alias를 다음 논리 필드에 연결합니다.

- 필수: `key`, `name`
- 선택: `lv1_key`, `lv1_name`, `name_path`, `leaf_entity_nm`
- 선택: `keyword_seqno`, `keyword_name`, `business_query`, `description`

SELECT는 **종단 경로마다 한 행**을 반환합니다. 조상 정보는 뷰에 이미 펼쳐져 있으므로
`lv1_key`, `lv1_name`, `name_path`를 그대로 매핑하며 부모 키로 트리를 재구성하지
않습니다. `name_path`가 비면 `name`이 경로 대신 쓰입니다.

기본 구성은 `sql/select_bq.sql`이며 `VUI_BQDOMAIN_HGIERARCHY`에서 계층을 읽고
`PRTL_BQDOMAIN`을 LEFT JOIN하여 설명(`ADD_INFO`)과 분류(`CAT_001`)만 가져옵니다.
이 뷰는 사용 중인 BQ만 담고 있어 `USE_YN` 조건이 없습니다.

Keyword가 필요하면 `sources.bq.sql_file`을 `sql/select_bq_with_keywords.sql`로 바꾸고
`keyword_seqno`, `keyword_name` 매핑과 `not_deleted` bind를 함께 복원합니다. Keyword
매핑이 없으면 모든 BQ의 허용 Keyword 목록이 비어 `target_keywords`는 항상 빈 배열이
되고 Keyword 결과 테이블에는 행이 쌓이지 않습니다. BQ 태깅 자체는 정상 동작합니다.

## 출력

`output.chunk_operations`는 청크 하나의 `TagResponse`를 저장할 DML을 실행 순서대로
정의합니다. 모든 작업은 같은 트랜잭션으로 실행되어 성공 시 Commit, 실패 시 Rollback됩니다.

허용되는 `row_source`와 사용할 수 있는 bind는 다음과 같습니다.

### `response`

한 청크당 한 번 실행됩니다.

```text
batch_id, chunk_id, status,
bqdomain_keys_csv, bqdomain_keys_json,
lv1_bqdomain_keys_csv, lv1_bqdomain_keys_json,
target_keywords_json, bq_tag_details_json,
bq_count, keyword_count, llm_call_count, tagged_at, error,
llm_latency_ms, retry_count
```

### `bq_details`

선택된 BQ마다 `executemany`로 실행됩니다.

```text
batch_id, chunk_id, bq_key, bq_name, leaf_name, relevance_score,
lv1_key, lv1_name, target_keywords_json
```

### `target_keywords`

선택된 BQ별 Keyword마다 `executemany`로 실행됩니다.

```text
batch_id, chunk_id, bq_key, seqno, keyword_name
```

### `bq_candidates`

선별된 후보마다 `executemany`로 실행됩니다. 채택되지 않은 후보도 포함됩니다.

```text
batch_id, chunk_id, bq_key, bq_name, name_path, rank_no,
select_score, confirm_score, accepted_yn, reject_reason,
evidence_json, rationale, evidence_verified_yn
```

`reject_reason`은 `BELOW_THRESHOLD`(확정 점수가 임계값 미달) 또는
`NOT_RETURNED`(확정 호출이 후보를 언급하지 않음)입니다. 채택된 행은 `NULL`입니다.

### `llm_calls`

LLM API 시도마다 한 행이며 `executemany`로 실행됩니다. 재시도된 실패 호출도 별도 행으로
제공됩니다.

```text
batch_id, chunk_id, node_bqdomain_key, node_depth, node_type,
llm_model, prompt_tokens, completion_tokens, latency_ms,
result_status, relevance_score, error_message
```

### `batch_summary`

배치 종료 후 한 번 실행됩니다.

```text
batch_id, started_at, finished_at, summary_json
```

배치 통계의 개별 필드도 bind로 사용할 수 있습니다.

출력 SQL은 `INSERT`, `UPDATE`, `DELETE`, `MERGE`를 사용할 수 있습니다. 따라서 기존 행
갱신, 신규 행 입력, MERGE Upsert, 이전 상세 삭제 후 재입력을 조합할 수 있습니다.
SQL이 사용한 bind만 자동으로 전달하므로 모든 논리 필드를 테이블에 저장할 필요는 없습니다.
`sql/update_tag_summary.example.sql`은 MERGE 대신 기존 행을 UPDATE하는 예시입니다.

## SQL 안전 제한

- 입력 SQL: `SELECT` 또는 읽기 전용 `WITH`
- 출력 SQL: `INSERT`, `UPDATE`, `DELETE`, `MERGE`
- `CREATE`, `ALTER`, `DROP`, `TRUNCATE` 등 DDL 금지
- SQL 파일 하나당 문장 하나만 허용
- SQL 파일의 값은 가능한 한 bind 변수로 전달
- 설정 파일 디렉터리 밖의 SQL 경로 금지

테이블 구조나 컬럼명이 변경되면 SQL과 결과 컬럼 매핑만 수정합니다. 내부 `Chunk`,
`BQLeaf`, `TagResponse` 및 분류 코드는 수정하지 않습니다.

현재 Word 기준 예시는 다음 파일에만 물리 스키마를 둡니다.

- `sql/select_chunks.sql`: `ING_DOCUMENT_CHUNKS` 청크 조회
- `sql/select_bq.sql`: BQ/Keyword 조회
- `sql/delete_*.sql`, `sql/insert_*.sql`: 결과 저장
- `pipeline.test.json`: SQL 실행 순서, 결과 alias 매핑, 고정 bind

실제 스키마를 받을 때는 PK/FK 타입, CLOB 처리, 상태 코드, DATE/TIMESTAMP, Sequence 또는
Identity/Trigger 사용 여부를 확인한 뒤 이 외부 파일만 운영본으로 복사해 수정합니다.
