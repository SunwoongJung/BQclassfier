# Codex 업무지시서: Milvus 기반 DFS BQ 태깅 배치 프로그램

## 1. 목표

기존 Milvus Collection에 저장된 청크를 순차 조회하고, Oracle의 BQ Domain 계층을 사내 OpenAI 호환 LLM으로 DFS 탐색하여 청크별 BQ Domain과 Target Keyword를 생성한 뒤 Oracle에 저장하는 Python 배치 프로그램을 구현한다.

프로그램은 가능한 한 단순하게 작성하되, 역할별 코드는 별도 Python 파일로 구분한다.

## 2. 이번 개발 범위

포함:

- Milvus에서 청크 ID와 원문 텍스트 조회
- Oracle에서 BQ Domain 계층 및 Target Keyword 조회
- 메모리상의 BQ 트리 구성 및 검증
- 사내 OpenAI 호환 LLM 호출
- DFS 기반 복수 BQ Domain 분류
- 최종 노드에서 BQ 분류와 Target Keyword 동시 추출
- TagResponse 생성
- Oracle 결과 테이블 및 실행 로그 저장
- 콘솔/파일 로그와 배치 종료 요약
- 단위 테스트 및 실행 문서

제외:

- UI 및 웹 화면
- FastAPI 또는 별도 API 서버
- 신규 임베딩 생성
- Dense/Sparse 검색
- Milvus 데이터 수정 또는 메타데이터 업데이트
- 리랭크 및 답변 생성
- BQ Pool 버전 관리
- BQ 추가·삭제·수정 감지
- 과거 데이터 소급 분류 정책
- 스케줄러 및 운영 배포 구성

## 3. 구현 전 확인

1. 저장소의 기존 코드, `AGENTS.md`, Python 버전, 의존성 파일을 먼저 확인한다.
2. 기존 프로젝트가 있으면 현재 구조와 코딩 규칙을 최대한 유지한다.
3. 실제 접속정보, 모델명, 테이블명, 컬럼명은 추정하지 않는다.
4. 값이 제공되지 않았다면 `.env.example`에는 빈 값 또는 명확한 예시만 작성한다.
5. 실제 Milvus나 Oracle 접속이 불가능하면 Mock 기반 테스트까지 완료하고, 미검증 항목을 최종 보고한다.

확정된 실행 조건:

- 특정 구버전 Python 호환 제약은 없다. 기존 저장소 제약이 없다면 Python 3.11 이상을 기준으로 구현한다.
- Oracle 접속은 `python-oracledb` Thin 모드를 사용한다.
- Oracle Client 설치를 요구하는 Thick 모드와 `cx_Oracle`은 사용하지 않는다.
- BQ Pool 및 결과 테이블은 이미 생성되어 있다고 가정한다.
- DDL 작성, 테이블/Sequence 자동 생성 및 스키마 변경 기능은 구현하지 않는다.

## 4. 권장 프로젝트 구조

기존 프로젝트 구조가 없다면 다음과 같이 구성한다.

```text
bq_tagging/
├── main.py                 # CLI 진입점
├── config.py               # .env 로드, 설정 검증
├── models.py               # 입력/출력 및 내부 데이터 모델
├── logging_config.py       # 콘솔/회전 파일 로그 설정
├── milvus_reader.py        # Milvus 청크 순차 조회
├── oracle_repository.py    # BQ Pool 조회 및 결과 저장
├── bq_tree.py              # 계층 트리 구성과 구조 검증
├── prompts.py              # 중간 노드/최종 노드 프롬프트
├── llm_client.py           # OpenAI 호환 비동기 LLM 클라이언트
├── dfs_tagger.py           # DFS 분류 엔진
├── batch_runner.py         # 청크 배치 및 동시성 제어
├── requirements.txt
├── .env.example
├── README.md
└── tests/
    ├── test_bq_tree.py
    ├── test_dfs_tagger.py
    ├── test_llm_validation.py
    └── test_config.py
```

불필요한 추상 클래스, DI 프레임워크, 이벤트 버스, 플러그인 구조는 만들지 않는다.

`requirements.txt`에는 최소한 OpenAI 호환 클라이언트, `pymilvus`, `python-oracledb`, Pydantic Settings, 재시도 및 테스트에 필요한 라이브러리만 포함한다. Oracle 연결은 별도 Oracle Client 설치 없이 동작하는 Thin 모드로 초기화한다.

## 5. 핵심 처리 흐름

```text
프로그램 시작
  → 환경변수 검증
  → 로그 초기화 및 batch_id 생성
  → Oracle BQ Pool 조회
  → BQ 트리 구성/검증
  → Milvus 청크 iterator 생성
  → 청크를 일정 크기로 나누어 병렬 처리
      → LLM 기반 DFS 탐색
      → 최종 TagResponse 생성
      → Oracle 저장
  → 처리 결과 집계
  → 배치 요약 로그 출력
```

Milvus의 Dense/Sparse 벡터 필드는 조회하지 않는다. 분류에 필요한 Scalar 필드만 조회한다.

## 6. BQ 트리 구성

Oracle에서 다음 논리 정보를 조회한다.

- BQ Domain Key
- 상위 BQ Domain Key
- BQ Domain명
- 사용 여부
- BQ Domain에 연결된 Target Keyword Key/SEQNO
- Target Keyword명
- Target Keyword 삭제 여부

처리 규칙:

- 사용 중인 BQ Domain만 포함한다.
- 삭제되지 않은 Target Keyword만 포함한다.
- 상위 Key가 없는 노드를 루트 후보로 구성한다.
- 최대 분류 깊이는 기본 5로 한다.
- 자식이 없으면 깊이가 5 미만이어도 최종 노드로 처리한다.
- 깊이 5에 도달하면 현재 노드를 최종 노드로 처리하고 더 내려가지 않는다.
- BQ 이름이 중복될 수 있으므로 모든 판단과 저장은 BQ Domain Key 기준으로 수행한다.
- LLM 후보에는 `BQ Domain Key`, `이름`, `전체 경로`를 제공한다.
- BQ ID 또는 Key 번호의 중간 누락은 오류로 처리하지 않는다.
- 사용하지 않는 `구분` 컬럼은 조회하거나 사용하지 않는다.

프로그램 시작 시 다음 오류를 검증한다.

- 중복 BQ Domain Key
- 존재하지 않는 부모를 참조하는 노드
- 순환 참조
- 최대 깊이 초과

구조 오류가 있으면 원인을 로그로 남기고 배치를 시작하지 않는다.

## 7. DFS 태깅 알고리즘

### 7.1 기본 원칙

- 하나의 청크에 여러 BQ Domain을 태깅할 수 있다.
- 현재 부모 아래의 모든 자식 후보는 한 번의 중간 노드 LLM 호출로 일괄 평가한다.
- 관련도 임계값 이상인 후보만 재귀 탐색한다.
- 통과한 여러 브랜치는 비동기로 병렬 탐색할 수 있다.
- 최종 노드에서는 BQ 관련도와 Target Keyword를 한 번의 LLM 호출로 함께 생성한다.
- 전체 최종 노드 결과를 관련도 내림차순으로 정렬한 뒤 상위 N개만 채택한다.

### 7.2 정확한 재귀 규칙

이전 예시 코드처럼 선택된 현재 노드를 다시 `_dfs([node])`에 넘겨 동일 노드를 반복 평가하면 안 된다.

선택된 노드가 중간 노드라면 반드시 그 노드의 `children`을 다음 평가 대상으로 전달한다.

```python
if selected_node.is_leaf or selected_node.depth >= max_depth:
    result = await evaluate_leaf(selected_node)
else:
    results = await dfs(selected_node.children)
```

각 재귀 호출에는 다음 문맥을 유지한다.

- 현재 깊이
- 전체 BQ 경로
- Lv1 BQ Domain Key와 이름
- LLM 호출 횟수

### 7.3 중간 노드 LLM 출력

```json
{
  "results": [
    {
      "bqdomain_key": "MKT",
      "relevance_score": 0.91
    }
  ]
}
```

검증 규칙:

- 응답 Key가 요청 후보 목록에 실제로 존재해야 한다.
- `relevance_score`는 0.0~1.0이어야 한다.
- 임계값 미만은 제거한다.
- 동일 Key가 반복되면 최고 점수 하나만 사용한다.
- LLM이 반환하지 않은 후보는 관련 없음으로 처리한다.

### 7.4 최종 노드 LLM 출력

Target Keyword는 Oracle에서 제공한 허용 후보만 선택하게 한다. 새로운 키워드를 생성하지 않는다.

```json
{
  "relevance_score": 0.93,
  "target_keywords": [
    {
      "seqno": 101,
      "name": "수율"
    },
    {
      "seqno": 102,
      "name": "CoWoS"
    }
  ]
}
```

검증 규칙:

- 임계값 미만이면 최종 태그로 채택하지 않는다.
- Keyword의 `seqno`와 `name`이 해당 BQ의 허용 후보와 일치해야 한다.
- 허용 목록에 없는 Keyword는 제거한다.
- BQ별 최대 Keyword 수를 적용한다.

## 8. LLM 클라이언트

사내 LLM은 OpenAI 호환 API로 호출한다. Claude/Anthropic 전용 SDK와 모델명은 사용하지 않는다.

요구사항:

- 비동기 OpenAI 호환 클라이언트 사용
- `base_url`, API Key, 모델명은 환경변수로 설정
- 중간 노드 모델과 최종 노드 모델을 별도로 설정 가능
- 동일 모델 사용도 가능
- System/User 메시지를 구분
- Temperature, 출력 토큰, 타임아웃, 재시도를 환경변수로 설정
- JSON mode 지원 여부를 환경변수로 설정
- JSON code fence 제거 및 Pydantic 검증
- 호출별 latency, token usage, retry, model을 로그에 기록
- 전체 청크 원문과 전체 프롬프트는 기본적으로 로그에 남기지 않음

최초 호출 실패 후 최대 재시도 횟수만큼 지수 백오프한다. 한 청크의 최종 실패가 전체 배치를 중단시키지 않도록 한다.

## 9. TagResponse

내부 최종 결과는 다음 구조를 기준으로 한다.

```json
{
  "chunk_id": "CHUNK_001",
  "tagging_status": "TAGGED",
  "bqdomain_keys": ["BQ_KEY_1"],
  "lv1_bqdomain_keys": ["MKT"],
  "target_keywords": ["수율", "CoWoS"],
  "bq_tag_details": [
    {
      "bqdomain_key": "BQ_KEY_1",
      "bqdomain_nm": "TSMC",
      "leaf_entity_nm": "TSMC",
      "relevance_score": 0.93,
      "lv1_bqdomain_key": "MKT",
      "lv1_bqdomain_nm": "시장",
      "target_keywords": [
        {
          "seqno": 101,
          "name": "수율"
        }
      ]
    }
  ],
  "llm_call_count": 6,
  "tagged_at": "2026-08-05T10:23:11Z",
  "error": null
}
```

상태값:

- `TAGGED`: 하나 이상의 최종 BQ가 채택됨
- `UNTAGGED`: 정상 처리됐지만 최종 BQ가 없음
- `FAILED`: 해당 청크 처리 중 복구하지 못한 오류 발생

청크 전체의 `target_keywords`는 세부 태그의 Keyword명을 중복 제거하여 구성한다.

## 10. Oracle 저장

기본 논리 테이블은 다음 네 종류로 구분한다. 실제 테이블명은 환경변수에서 읽는다.

- 청크 태깅 요약
- 청크-BQ 상세 결과
- 청크-BQ별 Target Keyword
- LLM/배치 실행 로그

모든 테이블과 필요한 Sequence는 이미 존재한다고 가정한다. 프로그램은 DDL을 실행하거나 테이블, 인덱스, Sequence를 생성·변경하면 안 된다.

권장 저장 순서:

1. 청크별 TagResponse 생성
2. 하나의 트랜잭션에서 해당 청크의 상세 BQ/Keyword 결과를 교체
3. 요약 결과를 MERGE 또는 동등한 Upsert로 저장
4. 성공 시 Commit, 실패 시 해당 청크 또는 현재 저장 단위만 Rollback

최소한 동일 `chunk_id`를 다시 실행해도 중복 Key 오류로 실패하지 않아야 한다. 복잡한 이력 관리나 버전 관리는 구현하지 않는다.

테이블명과 컬럼명은 SQL bind parameter로 전달할 수 없으므로, 환경변수에서 읽은 식별자는 허용 정규식으로 검증한 뒤에만 SQL 문자열에 삽입한다.

```text
^[A-Za-z][A-Za-z0-9_$#]*$
```

데이터 값은 반드시 bind parameter 또는 `executemany`로 전달한다. 접속정보나 데이터 값을 SQL 문자열에 직접 연결하지 않는다.

## 11. Milvus 조회

- Collection 전체를 메모리에 한 번에 올리지 않는다.
- Iterator 또는 Primary Key 기반 페이지 조회로 일정 Batch 단위 처리한다.
- 조회 필드는 환경변수로 지정한 청크 ID, 원문 텍스트 및 선택적 추적 필드만 사용한다.
- 벡터 필드는 출력 필드에서 제외한다.
- 빈 텍스트 또는 최소 길이 미만 텍스트는 LLM을 호출하지 않고 FAILED 또는 SKIPPED가 아닌 `UNTAGGED`로 처리하고 사유를 로그로 남긴다.
- Collection명과 필드명도 환경변수에서 읽고 Oracle 식별자와 동일하게 형식을 검증한다.

## 12. 환경변수

`.env.example`에 최소한 다음 항목을 제공한다. 비밀값은 비워둔다.

```dotenv
# Milvus connection
MILVUS_URI=
MILVUS_TOKEN=
MILVUS_USER=
MILVUS_PASSWORD=
MILVUS_DATABASE=default
MILVUS_COLLECTION=

# Milvus field mapping
MILVUS_ID_FIELD=chunk_id
MILVUS_TEXT_FIELD=content
MILVUS_DOC_ID_FIELD=doc_id
MILVUS_QUERY_EXPR=
MILVUS_READ_BATCH_SIZE=100

# Oracle connection
ORACLE_USER=
ORACLE_PASSWORD=
ORACLE_DSN=

# Oracle source tables
ORACLE_BQDOMAIN_TABLE=PRTL_BQDOMAIN
ORACLE_BQ_KEYWORD_MAP_TABLE=PRTL_BQDOMAIN_KEYWORD_MAPP
ORACLE_BQ_KEYWORD_TABLE=PRTL_BQDOMAIN_KEYWORD

# Oracle result tables
ORACLE_TAG_SUMMARY_TABLE=MIP_CHUNK_TAG_SUMMARY
ORACLE_BQ_TAG_TABLE=MIP_CHUNK_BQ_TAG
ORACLE_TARGET_KEYWORD_TABLE=MIP_CHUNK_TARGET_KEYWORD
ORACLE_TAGGING_LOG_TABLE=MIP_BQ_TAGGING_LOG

# Oracle BQ column mapping
COL_BQ_KEY=BQDOMAIN_KEY
COL_BQ_PARENT_KEY=UPPER_BQDOMAIN_KEY
COL_BQ_NAME=BQDOMAIN_NM
COL_BQ_USE_YN=USE_YN
COL_KEYWORD_SEQNO=BQDOMAIN_KEYWORD_SEQNO
COL_KEYWORD_NAME=BQDOMAIN_KEYWORD_NM
COL_KEYWORD_DEL_YN=DEL_YN

# OpenAI-compatible internal LLM
OPENAI_BASE_URL=
OPENAI_API_KEY=
LLM_MODEL_INTERMEDIATE=
LLM_MODEL_LEAF=
LLM_JSON_MODE=true
LLM_TEMPERATURE=0
LLM_TIMEOUT_SEC=30
LLM_MAX_RETRIES=2
LLM_INTERMEDIATE_MAX_TOKENS=512
LLM_LEAF_MAX_TOKENS=1024

# Tagging policy
MAX_DFS_DEPTH=5
INTERMEDIATE_THRESHOLD=0.5
LEAF_THRESHOLD=0.5
MAX_BQ_TAGS_PER_CHUNK=5
MAX_KEYWORDS_PER_BQ=10
MIN_CHUNK_TEXT_LENGTH=10
MAX_CHUNK_INPUT_TOKENS=800
MAX_CONCURRENT_CHUNKS=10
MAX_CONCURRENT_LLM_CALLS=10

# Logging
LOG_LEVEL=INFO
LOG_DIR=./logs
LOG_FORMAT=json
LOG_MAX_BYTES=10485760
LOG_BACKUP_COUNT=10
LOG_INCLUDE_CHUNK_TEXT=false
LOG_INCLUDE_LLM_RESPONSE=false
```

출력 테이블의 실제 컬럼명까지 변경 가능성이 크다면, `RESULT_COLUMN_MAPPING_JSON`과 같이 JSON 환경변수 하나로 매핑할 수 있게 구현해도 된다. 다만 현재는 과도한 범용화를 피하고 문서의 기본 컬럼명을 사용한다.

환경변수 값은 Pydantic Settings 또는 동등한 단일 설정 클래스에서 타입 변환과 범위 검증을 수행한다.

## 13. 로그 요구사항

UI가 없으므로 로그만으로 배치 상태와 오류 원인을 확인할 수 있어야 한다.

콘솔과 회전 파일에 구조화 로그를 동시에 기록한다.

주요 로그 필드:

- `timestamp`
- `level`
- `batch_id`
- `chunk_id`
- `depth`
- `parent_bqdomain_key`
- `candidate_count`
- `selected_keys`
- `selected_scores`
- `pruned_count`
- `llm_model`
- `prompt_tokens`
- `completion_tokens`
- `latency_ms`
- `retry_count`
- `tagging_status`
- `oracle_saved`
- `error_type`
- `error_message`

배치 처리 중 일정 건수마다 진행 상황을 출력하고, 종료 시 다음을 요약한다.

- Milvus 조회 건수
- TAGGED/UNTAGGED/FAILED 건수
- Oracle 저장 성공/실패 건수
- 총/평균 LLM 호출 수
- 총/평균 처리 시간
- 평균 LLM latency
- 총 재시도 횟수

## 14. CLI

최소한 다음 실행을 지원한다.

```bash
python main.py
python main.py --limit 1000
python main.py --chunk-id CHUNK_001
```

- 인자가 없으면 `MILVUS_QUERY_EXPR`에 해당하는 데이터를 순차 처리한다.
- `--limit`은 개발 및 검증용 최대 처리 건수다.
- `--chunk-id`는 특정 청크 단건 확인용이다.
- 불필요한 관리 API나 대시보드는 만들지 않는다.

## 15. 테스트

실제 외부 시스템 없이 실행 가능한 테스트를 작성한다.

필수 테스트:

1. BQ 계층 트리 정상 구성
2. 중복 Key, 고아 노드, 순환 참조 검출
3. 자식 없는 Lv3/Lv4 노드가 최종 노드로 처리됨
4. Lv5 노드에서 탐색 종료
5. 선택한 노드가 자기 자신이 아니라 실제 자식 목록으로 재귀됨
6. 여러 브랜치 복수 태깅
7. 중간 임계값 Pruning
8. 최종 결과 상위 N개 제한
9. 허용 목록 밖 Keyword 제거
10. 잘못된 JSON 응답 재시도 및 FAILED 처리
11. 테이블/컬럼 식별자 검증
12. TagResponse의 Lv1 정보가 BQ별로 올바르게 유지됨

테스트에서는 Milvus, Oracle, LLM을 Fake 또는 Mock으로 대체한다.

## 16. 구현 품질 기준

- Python 파일별 역할을 명확히 분리한다.
- 비동기 처리는 LLM과 청크 병렬화에만 사용한다.
- 전역 mutable 상태를 최소화한다.
- broad `except Exception: pass`를 사용하지 않는다.
- 오류를 숨기지 말고 청크 단위 FAILED와 로그로 남긴다.
- 전체 청크를 한 번에 메모리에 적재하지 않는다.
- BQ 이름이 아닌 BQ Key를 기준으로 검증하고 저장한다.
- LLM 응답을 신뢰하지 말고 항상 후보 목록과 대조한다.
- 실제 서비스 없이 테스트할 수 있게 외부 접근 코드를 얇게 분리한다.
- 단순성을 우선하며 이번 범위 밖 기능을 추가하지 않는다.

## 17. 완료 조건

다음을 모두 만족해야 완료다.

1. 역할별 Python 파일이 구현되어 있다.
2. `.env.example`만 수정하면 접속정보, 모델, 테이블/컬럼, 임계값과 동시성을 변경할 수 있다.
3. Milvus에서 벡터 필드 없이 청크를 배치 조회한다.
4. DFS가 실제 자식 노드로 내려가며 복수 브랜치를 처리한다.
5. 최종 노드에서 BQ 태깅과 Target Keyword 추출을 한 번에 수행한다.
6. TagResponse가 생성되고 Oracle 결과 테이블에 저장된다.
7. 콘솔/파일 로그와 배치 요약으로 처리 결과를 확인할 수 있다.
8. 필수 단위 테스트가 통과한다.
9. `README.md`에 설치, 환경변수, 실행, 테스트, 로그 확인, SQL 조회 예시가 있다.
10. 최종 답변에 생성/수정 파일, 실행한 테스트, 미검증 외부 연동 항목을 간결하게 보고한다.
11. Oracle 연결은 `python-oracledb` Thin 모드로 동작하며 Oracle Client 설치를 요구하지 않는다.
12. 기존 Oracle 테이블을 사용하고 어떠한 DDL도 자동 실행하지 않는다.

## 18. Codex 실행 지시

위 요구사항을 기준으로 구현하라. 먼저 저장소와 실행 환경을 확인하고, 필요한 경우 짧은 구현 계획을 세운 뒤 코드를 작성하라. 구현 후 테스트와 정적 검사를 실행하고 실패를 수정하라. 실제 접속정보나 스키마를 임의로 만들지 말고 `.env.example`에 설정 지점을 명확하게 남겨라. 요구 범위를 넘는 UI, API, 검색, 임베딩, 버전 관리 기능은 추가하지 마라.
