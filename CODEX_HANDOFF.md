# Codex 작업 인계 문서

기준일: 2026-08-05

저장소: `https://github.com/SunwoongJung/BQclassfier.git`

기준 브랜치: `main`

이 문서는 다른 컴퓨터의 Codex가 기존 대화와 구현 의도를 잃지 않고 바로 작업을
이어가기 위한 컨텍스트다. 실제 비밀번호, API Key, Oracle/Milvus 접속정보와 로컬
`.env` 내용은 포함하지 않는다.

## 새 Codex가 먼저 읽을 파일

1. `CODEX_HANDOFF.md` — 대화와 현재 상태
2. `README.md` — 설치, 실행, 로컬 테스트 방법
3. `PIPELINE_CONFIG.md` — 외부 입력/출력 스키마와 SQL 계약
4. `CODEX_BQ_TAGGING_IMPLEMENTATION.md` — 최초 구현 요구사항
5. `pipeline.example.json` 및 `pipeline.oracle-chunks.example.json` — 구성 예시

작업 시작 시 `git status`와 `git log -3 --oneline`을 먼저 확인한다. 기존 사용자 변경을
덮어쓰지 말고, `.env`, `logs/`, `outputs/`, `.venv/`는 커밋하지 않는다.

## 대화에서 확정된 핵심 결론

- 프로젝트는 Market Sensing을 위한 BQ(Business Query) 분류 배치다.
- 프로그램의 본질은 벡터 자체를 분류하는 것이 아니다. Embedding vector만으로는 원문의
  의미 판정을 LLM에 수행시킬 수 없으므로 반드시 청크된 원문 텍스트가 필요하다.
- 청크 원문을 기준으로 BQ 종단 경로 전체를 한 번에 제시해 상위 후보를 고르고(선별),
  그 후보만 다시 정밀 판정한다(확정). 청크당 LLM 호출은 2회다.
- BQ의 실제 5단계 명칭과 운영 데이터 구조는 아직 확정되지 않았다. 코드는 최대 5단계를
  지원하지만 입력된 트리의 실제 깊이에 맞춰 동작한다.
- 선별 호출은 임계값을 넘은 상위 `MAX_BQ_TAGS_PER_CHUNK`건만 키로 돌려받는다. 전건을
  채점시키면 출력 토큰이 후보 수에 비례해 늘고 그것이 그대로 배치 시간이 된다.
- 확정 호출은 근거를 함께 반환한다. 자유서술 이유는 사후 창작 여부를 검증할 수 없으므로
  **청크 원문에서 그대로 발췌한 구절**(`evidence`)을 받아 원문 포함 여부를 대조하고,
  결과를 `evidence_verified`로 남긴다. 선별 호출은 근거를 요구하지 않는다.
- 확정 결과는 점수순으로 정렬한 뒤 `MAX_BQ_TAGS_PER_CHUNK`만 남긴다.
- 실제 입력과 출력 스키마가 미정이므로 테이블명, 컬럼명, SELECT, INSERT/UPDATE/DELETE/
  MERGE를 코드 밖에서 바꿀 수 있어야 한다.
- 프로젝트 구조와 코드는 가능한 한 작고 단순하게 유지한다.
- 로컬 테스트는 Ollama의 OpenAI 호환 API를 사용한다. 향후 사내 OpenAI 호환 로컬 LLM은
  환경변수의 URL, Key, 모델명만 바꿔 연결할 수 있어야 한다.

## 사용자 요구사항 진행 이력

1. 최초 Markdown 요구사항을 읽고 할 일을 파악했다.
2. 단순한 Python 패키지 구조로 DFS BQ 태깅 초안을 구현했다.
3. 문서에 운영 input 스키마와 예시 데이터가 충분히 확정되어 있지 않음을 확인했다.
4. BQ가 Market Sensing 관련 Business Query라는 사용자 설명을 반영했다.
5. 벡터값이 아니라 원문 청크가 필수라는 결론을 확정했다.
6. 가상 청크, 가상 BQ Taxonomy, 가상 출력 데이터를 만들었다.
7. 입력과 출력의 물리 스키마 및 SQL을 외부 JSON/SQL로 분리했다.
8. Ollama `qwen3.5:4b-q8_0`으로 로컬 테스트할 수 있게 구성했다.
9. 전체 가상 청크 실행과 JSONL 결과 저장 기능을 추가했다.
10. VS Code F5 실행 설정과 청크/LLM/DFS/최종 판정 실시간 로그를 추가했다.
11. 최종 Top-N에 살아남은 BQ 경로만 보여주는 요약 로그를 추가했다.

## 현재 실행 구조

```text
Milvus 또는 Oracle SQL에서 원문 청크 조회
                 +
     Oracle SQL에서 BQ 종단 경로 조회
                 ↓
  선별 1회 + 확정 1회 (FlatTagger)
                 ↓
       최종 BQ/Keyword/경로 확정
                 ↓
 외부 DML을 순서대로 실행하여 Oracle 저장
```

주요 코드 역할:

- `main.py`: 실제 데이터 배치 진입점과 객체 연결
- `bq_tagging/bq_tree.py`: 로컬 샘플 계층 평탄화 전용(운영 경로 미사용)
- `bq_tagging/flat_tagger.py`: 선별/확정 2회 호출, 임계값, 근거 검증, 최종 경로 로그
- `bq_tagging/llm_client.py`: Ollama/사내 LLM 공용 OpenAI 호환 클라이언트
- `bq_tagging/prompts.py`: 선별/확정 JSON 응답 프롬프트
- `bq_tagging/batch_runner.py`: 청크 동시 처리, 저장, 배치 집계
- `bq_tagging/milvus_reader.py`: Milvus 원문 청크 입력
- `bq_tagging/oracle_repository.py`: Oracle 입력과 외부 DML 출력
- `bq_tagging/pipeline_config.py`: 외부 JSON/SQL 설정과 안전 검증
- `bq_tagging/llm_smoke_test.py`: DB 없는 로컬 Ollama 테스트

## 가변 입력 계약

청크 입력은 다음 중 하나다.

- `milvus`: Collection, filter, 논리 필드와 실제 필드 매핑을 Pipeline JSON에 작성
- `oracle_sql`: 외부 SELECT SQL, bind, 논리 컬럼과 결과 컬럼 매핑을 Pipeline JSON에 작성

LLM 분류에 필요한 최소 청크 데이터는 다음과 같다.

- `chunk_id`: 필수, 청크 식별자
- `text`: 필수, 청크 원문
- `document_id`: 선택
- `metadata`: 선택, 자유로운 이름의 필드 매핑

BQ는 Oracle SELECT가 종단 경로마다 한 행씩 반환한다. 논리적으로 필요한 값은 다음과 같다.

- BQ Key, BQ 이름
- Lv1 Key/이름, 전체 이름 경로, Leaf 엔티티명
- Business Query, 설명
- Target Keyword SEQNO와 이름(선택)

실제 컬럼명은 `pipeline*.json`의 `columns`에서 바꾼다.

## 가변 출력 계약

현재 출력 어댑터는 Oracle SQL이다. DML 파일과 실행 순서는 Pipeline JSON에서 지정한다.
지원 SQL은 `INSERT`, `UPDATE`, `DELETE`, `MERGE`이며 DDL과 다중 문장은 거부한다.

코드가 제공하는 논리 row source:

- `response`: 청크 단위 분류 요약
- `bq_details`: 선택된 BQ별 상세
- `target_keywords`: BQ별 선택 Keyword
- `batch_summary`: 배치 실행 집계

실제 테이블명, 컬럼명, upsert/delete 정책은 `sql/` 파일만 교체하여 맞춘다. 청크 단위
출력 연산은 한 트랜잭션이며 실패 시 해당 청크의 저장을 롤백한다.

## 로컬 Ollama 설정과 검증 결과

공유 가능한 설정 예시는 `.env.ollama.example`에 있다.

```dotenv
OPENAI_BASE_URL=http://127.0.0.1:11434/v1
OPENAI_API_KEY=ollama
LLM_MODEL_INTERMEDIATE=qwen3.5:4b-q8_0
LLM_MODEL_LEAF=qwen3.5:4b-q8_0
LLM_REASONING_EFFORT=none
```

Qwen 3.5가 reasoning에 출력 토큰을 모두 사용하여 `content`가 비는 현상이 있었고,
`LLM_REASONING_EFFORT=none`으로 해결했다. 사내 서버가 이 매개변수를 지원하지 않으면
환경변수를 빈 값으로 두어 요청에서 제외한다.

전체 가상 청크 실행 명령:

```powershell
$env:PYTHONUTF8='1'
.\.venv\Scripts\python.exe -m bq_tagging.llm_smoke_test --all --output outputs/ollama_results.jsonl
```

2026-08-05 실행 결과는 총 5건 모두 `TAGGED`, 실패 0건, LLM 호출 총 15회였다.

- `CHUNK_001` → `MKT_SUPPLY`
- `CHUNK_002` → `MKT_DEMAND`
- `CHUNK_003` → `MKT_POLICY`
- `CHUNK_004` → `MKT_COMPETITOR`
- `CHUNK_005` → `MKT_SUPPLY`

이 결과는 연결과 분류 흐름 검증용이다(당시 DFS 구조 기준). 4B 모델이 `CHUNK_001`에서 `물류비` 같은 유사
Keyword를 과잉 선택한 사례가 있으므로 운영 품질을 의미하지 않는다.

## 로그 계약

Ollama 테스트와 실제 데이터 배치는 모두 공통 `FlatTagger`를 사용하므로 동일한 로그가
출력된다.

```text
청크 판정 시작 | chunk=... | text=...
LLM 호출 완료 | model=... | latency_ms=... | tokens=...+...
후보 선별 | chunk=... | candidates=... | returned=... | shortlist=... | scores=...
최종 판정 | bq=... | score=... | keywords=... | accepted=... | evidence_verified=... | rationale=...
근거 미검증 | chunk=... | bq=... | evidence=...
최종 선택 경로 | chunk=... | paths=LV1 > LV2 > ... > LEAF
청크 판정 완료 | status=... | bq=... | keywords=... | calls=...
```

- 최종 선택 경로는 확정 임계값, 점수 정렬, Top-N 제한까지 통과한 경로만 포함한다.
- 복수 경로는 `||`로 구분하고 결과가 없으면 `NONE`을 출력한다.
- 여러 청크를 병렬 처리하면 로그 순서가 섞일 수 있으므로 `chunk`로 구분한다.
- 콘솔과 `logs/bq_tagging.log`에 기록한다.
- VS Code에서는 `.vscode/launch.json`의 `Ollama - 전체 청크 로그`를 선택하고 F5를 누른다.

## 현재 검증 상태와 남은 작업

현재 단위 테스트 결과는 `53 passed`다. 단위 테스트는 Oracle, Milvus, LLM을 Fake로
대체하므로 접속정보 없이 실행된다.

2026-08-06에는 루트의 `BQ_Tagging_Dev_Spec_2.docx`를 기준으로 외부 DB 계약을 다시
정비했다. 기본 Pipeline은 Oracle `ING_DOCUMENT_CHUNKS` 입력 예시를 사용하고, Milvus
입력은 `pipeline.milvus.example.json`으로 분리했다. Word의 `MIP_*` 결과 DML과 LLM 호출
단위 `llm_calls` row source를 추가했으며, 테이블명·컬럼명·SELECT/DML은 계속 Pipeline
JSON과 `sql/` 밖에만 둔다. 제공된 스키마 기준 실행 구성은 `pipeline.test.json`이며,
다른 환경에서는 외부 파일만 운영본으로 복사해 조정한다.
`table_schema.txt`의 입력 스키마를 확인했으며 기본 Oracle 청크 SELECT는 상태 필터 없이
전건을 조회한다(`--chunk-id`, `--limit`만 선택 적용). `LATENCY_MS`는 정수로 저장하고
정확한 중간값은 0 방향으로 반올림한다. Rate Limit 재시도 소진 시 청크 상태는 Word의
정책대로 `PENDING`으로 저장한다.

2026-08-07에는 태깅 근거 추적과 처리량을 보강했다. `LeafResponse`/`BQTagDetail`에
`evidence`, `rationale`, `evidence_verified`를 추가했고 상세 JSON을 통해
`MIP_CHUNK_TAG_SUMMARY.BQ_TAG_DETAILS`에 저장되므로 결과 테이블 DDL은 바꾸지 않았다.
`sql/select_bq.sql`이 `ADD_INFO`, `CAT_001`을 읽고 Pipeline JSON에서 `description`,
`business_query`로 매핑하도록 바꿔, 이전까지 BQ 이름만 보고 판정하던 문제를 해결했다.
`INTERMEDIATE_THRESHOLD` 기본값을 0.6으로 올리고 `LLM_LEAF_MAX_TOKENS`를 1536으로
늘렸다. `BatchRunner`는 고정 웨이브(`_process_group`) 대신 슬라이딩 윈도
(`_process_stream`)로 바꿨다. 웨이브 방식은 그룹마다 가장 느린 청크가 나머지 워커를
놀리는 구조였고, 청크별 DFS 비용 편차가 커서 손실이 컸다.

같은 날 BQ 계층 입력을 `VUI_BQDOMAIN_HGIERARCHY` 뷰로 교체했다. 이 뷰는 흩어져 있던
계층을 1 종단 경로 = 1 ROW로 펼친 것이다(뒤에 적었듯 이 시점에는 뷰가 모든 노드를
담는다고 잘못 가정했고, 실제로는 종단 경로만 담는다). 뷰가 활성 BQ만 담고 있어 `USE_YN`
조건은 제거했고, 설명(`ADD_INFO`)과 분류(`CAT_001`)만 `PRTL_BQDOMAIN`에서 LEFT JOIN한다.
Keyword는 일단 제외했으며 되살릴 때는 `sql/select_bq_with_keywords.sql`로 `sql_file`을
바꾸고 keyword 매핑과 `not_deleted` bind를 함께 복원한다.

같은 날 DFS를 걷어내고 `FlatTagger`로 교체했다. 뷰가 종단 경로만 담으므로 중간 노드에
자기 행이 없고, 부모 인접 방식인 `build_bq_tree`는 orphan 에러로 죽는다. 리프 468건은
프롬프트에 한 번에 실어도 약 1.3만 토큰이라 계층 탐색 없이 전체를 제시할 수 있다.
선별 호출은 전체 후보에서 상위 `MAX_BQ_TAGS_PER_CHUNK`건만 키로 돌려받아 출력 토큰을
후보 수와 무관하게 고정하고(전건 채점은 468건 기준 출력 5,600토큰으로 decode만 2분),
확정 호출이 그 몇 건만 정밀 판정하며 근거를 만든다. 선별은 `LLM_MODEL_INTERMEDIATE`,
확정은 `LLM_MODEL_LEAF`를 쓴다. `MIP_BQ_TAGGING_LOG.NODE_TYPE`은 `SELECT`/`CONFIRM`이고
호출당 한 행이라 `NODE_BQDOMAIN_KEY`는 비고 `NODE_DEPTH`는 1로 고정된다.

아직 확인하지 못한 항목:

- 실제 사내 Milvus Collection의 필드와 원문 보유 여부
- 실제 Oracle BQ/Keyword 테이블과 5단계 계층 데이터
- 실제 Oracle 결과 테이블 및 필요한 INSERT/UPDATE 정책
- 실제 사내 OpenAI 호환 LLM의 URL, 인증, 모델명, JSON 응답 호환성
- 실제 DB를 연결한 end-to-end 통합 실행
- 업무 담당자가 확정한 BQ 정의와 정답 데이터 기반 정확도 평가

실데이터를 받으면 먼저 Pipeline JSON과 `sql/`만 복사하여 실제 이름에 맞춘다. 논리
모델이나 분류 코드를 바로 고치지 말고 외부 매핑으로 해결 가능한지 우선 확인한다.

## Git 이력

- `ecb44c6` — `Implement configurable DFS BQ tagging batch`
- `d67f758` — `Externalize pipeline queries and output DML`
- `2d4e747` — `Add real-time DFS classification logging`

## 다른 컴퓨터의 Codex에 전달할 시작 프롬프트

아래 내용을 새 Codex 대화에 입력하면 된다.

```text
이 저장소는 Market Sensing용 BQ 분류 배치 프로젝트다.
먼저 CODEX_HANDOFF.md 전체를 읽고, README.md와 PIPELINE_CONFIG.md를 확인해.
git status와 최근 커밋을 확인한 다음 현재 구현과 테스트 상태를 요약해줘.
벡터가 아니라 원문 청크를 LLM 선별/확정 2회 호출로 분류하며, 입력/출력 스키마와 SQL은
코드 밖에서 변경하는 현재 설계를 유지해. .env나 비밀값은 커밋하지 마.
이후 내가 제공하는 실제 데이터 스키마에 맞춰 Pipeline JSON과 SQL부터 조정해줘.
```
