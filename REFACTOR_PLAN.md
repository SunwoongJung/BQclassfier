# 리팩토링 계획 — 레벨 BFS 분류 + 실험 UI

기준일: 2026-08-08 · 대상: `flat-tagger-two-call-classification` 이후 신규 브랜치

## 목표

청크 분류를 **레벨 단위 BFS**로 바꾸고, 방향·임계값·상위 개수·프롬프트·원본 스키마를
UI에서 조정하며 실험을 반복한다. 결과는 판단 과정을 되짚을 수 있는 형태로 남긴다.

## 확정 사항

| 항목 | 결정 |
|---|---|
| 판정 근거 | `BQDOMAIN_NM` **만** 사용. `ADD_INFO`, `CAT_001`, `LEAF` 는 읽지 않음 |
| 계층 원천 | `PRTL_BQDOMAIN` + `UPPER_BQDOMAIN_KEY`, Python 조립. 뷰 사용 안 함 |
| 계층 캐시 | 로컬 JSON. 재생성 옵션을 켠 실행에서만 DB 조회 |
| 결과 저장 | Oracle 신규 `BQX_*` 테이블. 기존 `MIP_*` 미사용 |
| 청크 입력 | 변경 없음 (`ING_DOCUMENT_CHUNKS`) |
| 배치 분할 | 설정으로 두되 기본 0(분할 없음) |

## 1. 계층 데이터

`PRTL_BQDOMAIN`에서 `BQDOMAIN_KEY`, `UPPER_BQDOMAIN_KEY`, `BQDOMAIN_NM`, `USE_YN`만
읽는다. `bq_tagging/bq_tree.py`가 cycle·orphan·depth 검증을 이미 갖고 있으므로
그대로 재사용해 트리를 만들고 레벨·경로를 계산한다.

`data/hierarchy.json`에 캐시한다. 파일이 있으면 DB를 조회하지 않는다.

```json
{
  "generated_at": "2026-08-08T09:00:00Z",
  "source_table": "PRTL_BQDOMAIN",
  "max_level": 5,
  "level_counts": {"1": 8, "2": 46, "3": 210, "4": 380, "5": 291},
  "nodes": [
    {"key": "C07", "parent_key": "C", "nm": "memory solution",
     "level": 2, "terminal": false, "name_path": "제품 > memory solution"}
  ]
}
```

## 2. BFS 분류

한 레벨의 후보 전체를 **한 번의 호출**로 비교한다. 모델은 전건을 채점하지 않고
**상위 `TOP_N`개만** 점수와 함께 반환한다. 전건 채점은 출력 토큰이 후보 수에
비례해 늘고 그것이 그대로 배치 시간이 되기 때문이다(후보 291건 기준 출력 약
3,500토큰 = decode만 70초).

### 순방향 (FORWARD, top-down)

```
레벨 1 전체        → 1콜 → 임계값 통과분
  통과분의 자식     → 1콜 → 통과분
  ...
  종단 도달         → 최종 top-N
```

호출 수 ≈ 트리 깊이. 상위에서 잘못 버리면 그 아래가 통째로 사라진다.

### 역방향 (BACKWARD, bottom-up)

최하위부터 올라가며 검증한다. 각 단계의 비교 대상은 **직전 단계 생존자의 부모**이며
그 레벨 전체가 아니다.

```
레벨 5 전체(291)   → 1콜 → 통과분 (예: C0701, C0702, B0104)
  ↑ 그 부모만(3건) → 1콜 → 통과분 (C07, B01)
  ↑ 그 부모만      → 1콜 → ...
  루트 도달        → 조상 체인이 전부 통과한 종단 경로가 최종 결과
```

호출 수 ≈ 트리 깊이. 첫 호출만 크고 이후는 후보가 급격히 줄어든다. 상위 오판으로
서브트리가 날아가지 않고, 종단이 회사명 같은 구체적 엔티티라 모델이 판단하기 쉽다.

**깊이가 불균일한 경우**: 각 단계의 후보 집합은 `생존자의 부모` ∪ `그 레벨의 종단
노드`로 구성한다. 레벨 3에서 끝나는 가지도 누락되지 않는다.

**최종 점수**: 종단 노드의 점수를 기본으로 쓴다. 레벨별 점수를 모두 저장하므로
나중에 최솟값이나 곱으로 바꿀 수 있다.

## 3. 설정 항목

UI에서 조정하고 실행마다 스냅샷으로 저장한다.

| 설정 | 기본값 | 의미 |
|---|---|---|
| `DIRECTION` | `BACKWARD` | 순방향 / 역방향 |
| `SCORE_THRESHOLD` | 0.5 | 생존 기준 점수 |
| `TOP_N` | 5 | 레벨마다 남길 상위 개수 |
| `MAX_CANDIDATES_PER_CALL` | 0 | 0이면 분할 없음. 후보가 비정상적으로 많을 때만 |
| `REGENERATE_HIERARCHY` | off | 켰을 때만 DB 조회 후 캐시 재생성 |

배치 분할을 켜면 배치 간 점수 스케일이 어긋난다는 점을 UI에 경고로 표시한다.

## 4. 프롬프트

사람이 고치는 지시문과 코드가 채우는 데이터를 분리한다.

```
prompts/level_judgment.txt       지시문 (UI 편집)
prompts/level_judgment.default   최초값, 되돌리기용
```

저장 시 필수 플레이스홀더가 빠지면 거부한다.

| 플레이스홀더 | 코드가 채우는 값 |
|---|---|
| `{level}` | 현재 레벨 |
| `{direction}` | `top-down` / `bottom-up` |
| `{candidates}` | 후보 목록 (`key`, `nm`, `name_path`) |
| `{chunk}` | 청크 원문 |
| `{top_n}` | 반환 상한 |

## 5. 결과 저장

DDL은 [sql/ddl/bqx_tables.sql](sql/ddl/bqx_tables.sql)에 있다.

| 테이블 | 내용 |
|---|---|
| `BQX_RUN` | 실행 1건. 설정과 지시문 전문 스냅샷 |
| `BQX_RUN_CHUNK` | 청크별 최종 결과 |
| `BQX_RUN_LEVEL` | 레벨 호출 1건. 비교 대상 수, 토큰, 지연 |
| `BQX_RUN_CANDIDATE` | 레벨별로 모델이 반환한 후보와 점수·근거 |

`PROMPT_TEXT`를 실행마다 통째로 저장하는 것이 핵심이다. 지시문을 고친 뒤에도 과거
실행이 어떤 문구로 나온 결과인지 확인할 수 있어야 한다.

실행(`RUN_ID`) 단위로 닫힌다. 실행 간 결과를 참조하거나 비교하지 않는다.

## 6. UI (WOONG_AI 양식)

FastAPI가 정적 SPA를 서빙한다. 빌드 단계 없음. 사이드바 + 상단바 + 탭 구성과
디자인 토큰을 WOONG_AI `app/web`에서 가져온다.

```
webapp/
  server.py             FastAPI 진입점
  api/                  엔드포인트
  web/index.html
  web/static/app.js
  web/static/styles.css
```

| 탭 | 기능 |
|---|---|
| 실험 실행 | 방향·임계값·top-N·배치 크기, 계층 재생성 체크, 청크 범위, 실행/중단, 진행률 |
| 프롬프트 | 지시문 편집, 플레이스홀더 검증, 기본값 되돌리기 |
| 계층 | 생성된 트리 조회(레벨별 접기/펼치기), 노드 수·생성 시각, 재생성 |
| 스키마 설정 | 청크·BQ SELECT의 테이블·컬럼 매핑 편집, 연결 테스트 |
| 결과 | 실행 선택 → 청크 목록 → 레벨별 판단 과정 |

### 결과 탭

청크를 고르면 한 화면에서 다음이 보인다.

- 원문
- 레벨 진행을 단계로 표시: 각 단계의 비교 대상 수, 반환된 후보와 점수, 생존 여부
- 최종 top-N 경로와 점수
- 각 판정의 근거(`RATIONALE`)
- 호출별 토큰·지연시간

역방향이면 단계가 레벨 5 → 1 순서로 그려진다.

## 7. 폐기 대상

| 대상 | 사유 |
|---|---|
| `bq_tagging/flat_tagger.py` | `bfs_tagger.py`로 대체 |
| `sql/insert_*.sql`, `sql/delete_*.sql` | `MIP_*` 출력 폐기 |
| `sql/ddl/mip_tables.sql` | 동일 |
| `sql/select_bq*.sql` | `PRTL_BQDOMAIN` 조회로 대체 |
| `ui/` | `webapp/`으로 대체 |
| `pipeline_config`의 `output` 섹션 | 출력이 `BQX_*`로 고정 |
| `models.py`의 `description`, `business_query`, `leaf_entity_nm` | NM만 사용 |

`bq_tree.py`, `llm_client.py`, `batch_runner.py`, `config.py`, `logging_config.py`는
유지한다.

## 8. 작업 순서

1. 계층 생성기 + JSON 캐시 — DB 없이 샘플로 검증
2. `BQX_*` 저장 계층
3. 프롬프트 템플릿 + 플레이스홀더 검증
4. `BfsTagger` — 순방향 먼저, 역방향 이어서
5. 실행 오케스트레이션 (`batch_runner` 재사용)
6. FastAPI 엔드포인트
7. SPA — 실행 → 계층 → 프롬프트 → 결과 → 스키마 순
8. 폐기 대상 제거, 문서 정리

각 단계에 단위 테스트를 함께 만든다. 외부 서비스 없이 도는 현재 원칙을 유지한다.

## 남은 확인 사항

1. `PRTL_BQDOMAIN` 레벨별 노드 수 — 배치 분할 필요 여부 판단용 (4단계까지는 없어도 진행 가능)
2. 깊이 불균일 처리 — 위 2절의 `생존자의 부모 ∪ 그 레벨 종단 노드` 방식이 맞는지
