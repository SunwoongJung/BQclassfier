# 스키마 매핑 파일

`schema.example.json`은 코드가 사용하는 논리 필드와 실제 Milvus/Oracle 물리 이름을
연결합니다. 실제 스키마가 확정되면 이 파일을 복사하여 값만 변경하고 `.env`의
`SCHEMA_CONFIG_PATH`가 새 파일을 가리키게 합니다.

```dotenv
SCHEMA_CONFIG_PATH=./schema.production.json
```

## Milvus

- `collection`: 실제 Collection명
- `fields.chunk_id`: 청크 고유 ID 필드
- `fields.text`: 원문 텍스트 필드. 분류에 반드시 필요합니다.
- `fields.document_id`: 선택적 원문 문서 ID. 없으면 `null`로 설정합니다.
- `fields.metadata`: `논리 메타데이터명: 실제 Milvus 필드명` 형태의 자유 매핑입니다.

벡터 필드는 매핑하지 않으므로 조회 대상에 포함되지 않습니다.

## Oracle

- `schema_name`: Oracle Owner/Schema. 현재 사용자 스키마이면 `null`입니다.
- `tables`: BQ 원천 및 태깅 결과의 실제 테이블명
- `columns`: 테이블별 논리 필드와 실제 컬럼명
- `values.active`: 사용 중 BQ를 나타내는 실제 값
- `values.not_deleted`: 삭제되지 않은 Keyword를 나타내는 실제 값

`bq_domain`의 다음 컬럼은 선택 사항이며 실제 데이터에 없으면 `null`로 둡니다.

- `business_query`
- `description`
- `include_criteria`
- `exclude_criteria`

포함·제외 기준 컬럼은 JSON 배열 문자열 또는 일반 문자열을 지원합니다.

```json
["생산 중단", "공급 감소"]
```

모든 Schema, Collection, Table, Column 식별자는 다음 형식으로 검증됩니다.

```text
^[A-Za-z][A-Za-z0-9_$#]*$
```

Schema와 Table은 별도 필드이므로 `OWNER.TABLE`을 테이블명에 직접 입력하지 않습니다.
데이터 값은 매핑 파일에 넣지 않고 Oracle bind 변수로 전달됩니다.

## 변경 가능한 범위

매핑 파일만 수정하여 다음을 변경할 수 있습니다.

- Milvus Collection과 Scalar 필드명
- 선택적 메타데이터 필드
- Oracle Schema와 테이블명
- 원천/결과 테이블별 컬럼명
- 활성/미삭제 상태 코드
- BQ 질문·설명·포함·제외 기준 컬럼의 사용 여부

테이블 관계나 저장 테이블 수가 완전히 달라지는 경우에는 매핑만으로 해결할 수 없으며
Oracle 어댑터의 SQL을 해당 물리 모델에 맞게 변경해야 합니다. DFS와 내부 데이터 모델은
그 변경의 영향을 받지 않습니다.
