# 외부 입력·출력 파이프라인 설정

`pipeline.example.json`은 데이터 원천, SELECT 결과 매핑, 출력 SQL 작업을 정의합니다.
실제 환경에서는 이 파일을 복사하고 `.env`의 경로만 변경합니다.

```dotenv
PIPELINE_CONFIG_PATH=./pipeline.production.json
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
`pipeline.oracle-chunks.example.json`과 `sql/select_chunks.example.sql`에 있습니다.
`--chunk-id`와 `--limit`을 사용하려면 SQL에 각각 `chunk_id_bind`, `limit_bind`와 같은
bind가 있어야 합니다.

## BQ 입력

`sources.bq.sql_file`의 SELECT는 BQ와 Keyword가 결합된 평면 행을 반환합니다. 같은
BQ가 Keyword 수만큼 반복되는 것은 허용되며, BQ 기본 정보는 반복 행에서 일치해야 합니다.

`columns`는 SELECT 결과 컬럼명 또는 alias를 다음 논리 필드에 연결합니다.

- 필수: `key`, `parent_key`, `name`
- 선택: `keyword_seqno`, `keyword_name`, `business_query`, `description`
- 선택: `include_criteria`, `exclude_criteria`

포함·제외 기준은 JSON 배열 문자열 또는 일반 문자열을 받을 수 있습니다.

## 출력

`output.chunk_operations`는 청크 하나의 `TagResponse`를 저장할 DML을 실행 순서대로
정의합니다. 모든 작업은 같은 트랜잭션으로 실행되어 성공 시 Commit, 실패 시 Rollback됩니다.

허용되는 `row_source`와 사용할 수 있는 bind는 다음과 같습니다.

### `response`

한 청크당 한 번 실행됩니다.

```text
chunk_id, status, bqdomain_keys_json, lv1_bqdomain_keys_json,
target_keywords_json, llm_call_count, tagged_at, error,
llm_latency_ms, retry_count
```

### `bq_details`

선택된 BQ마다 `executemany`로 실행됩니다.

```text
chunk_id, bq_key, bq_name, leaf_name, relevance_score,
lv1_key, lv1_name, target_keywords_json
```

### `target_keywords`

선택된 BQ별 Keyword마다 `executemany`로 실행됩니다.

```text
chunk_id, bq_key, seqno, keyword_name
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
`BQDomain`, `TagResponse` 및 DFS 코드는 수정하지 않습니다.
