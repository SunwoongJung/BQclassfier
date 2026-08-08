-- BQ 분류 실험 결과 스키마 (BQX_ = BQ eXperiment)
-- 기존 MIP_* 결과 테이블은 사용하지 않는다. 실행(RUN_ID) 단위로 닫히며
-- 실행 간 결과를 참조하거나 비교하지 않는다.
--
-- 판정에 쓰는 계층 데이터는 BQDOMAIN_NM 만 사용한다. ADD_INFO, CAT_001, LEAF 는
-- 읽지 않으며, 형제 후보 중 가장 연관된 이름을 고르는 상대 비교 방식이다.

-------------------------------------------------------------------------------
-- 실험 실행 1건. 설정과 지시문을 통째로 스냅샷해 결과 해석의 근거를 남긴다.
-------------------------------------------------------------------------------
CREATE TABLE BQX_RUN (
  RUN_ID                  VARCHAR2(64)   NOT NULL,
  STARTED_TM              DATE,
  FINISHED_TM             DATE,
  DIRECTION               VARCHAR2(16),   -- FORWARD(top-down) / BACKWARD(bottom-up)
  SCORE_THRESHOLD         NUMBER(5,4),    -- 생존 기준 점수
  TOP_N                   NUMBER(3),      -- 레벨마다 남길 상위 개수
  MAX_CANDIDATES_PER_CALL NUMBER(5),      -- 0 이면 배치 분할 없음
  LLM_MODEL               VARCHAR2(64),
  PROMPT_TEXT             CLOB,           -- 실행 시점 지시문 전문
  HIERARCHY_GENERATED_TM  DATE,           -- 사용한 계층 캐시의 생성 시각
  HIERARCHY_NODE_CNT      NUMBER(6),
  HIERARCHY_MAX_LVL       NUMBER(2),
  CHUNK_CNT               NUMBER(8),
  TAGGED_CNT              NUMBER(8),
  UNTAGGED_CNT            NUMBER(8),
  FAILED_CNT              NUMBER(8),
  TOTAL_LLM_CALL_CNT      NUMBER(10),
  STATUS                  VARCHAR2(16),   -- RUNNING / DONE / FAILED / STOPPED
  ERR_MSG                 VARCHAR2(2000),
  REG_TM                  DATE,
  CONSTRAINT PK_BQX_RUN PRIMARY KEY (RUN_ID)
);

-------------------------------------------------------------------------------
-- 청크별 최종 결과.
-------------------------------------------------------------------------------
CREATE TABLE BQX_RUN_CHUNK (
  RUN_ID         VARCHAR2(64)  NOT NULL,
  CHUNK_ID       VARCHAR2(128) NOT NULL,
  STATUS         VARCHAR2(16),  -- TAGGED / UNTAGGED / FAILED / PENDING
  FINAL_KEYS     VARCHAR2(2000),-- 최종 채택 BQDOMAIN_KEY CSV
  FINAL_JSON     CLOB,          -- 최종 top-N 상세(키, 이름, 경로, 점수, 근거)
  LLM_CALL_CNT   NUMBER(5),
  PROMPT_TOKENS  NUMBER(10),
  COMPLETION_TOKENS NUMBER(10),
  ELAPSED_MS     NUMBER(10),
  ERR_MSG        VARCHAR2(2000),
  REG_TM         DATE,
  CONSTRAINT PK_BQX_RUN_CHUNK PRIMARY KEY (RUN_ID, CHUNK_ID)
);

CREATE INDEX IX_BQX_RUN_CHUNK_STATUS ON BQX_RUN_CHUNK (RUN_ID, STATUS);

-------------------------------------------------------------------------------
-- 레벨 단위 LLM 호출 1건. 배치 분할을 켜면 배치마다 한 행이다.
-- STEP_NO 는 진행 순서다. 역방향이면 LVL 은 5,4,3.. 으로 내려가지만
-- STEP_NO 는 1,2,3.. 으로 올라가므로 UI 가 순서대로 그릴 수 있다.
-------------------------------------------------------------------------------
CREATE TABLE BQX_RUN_LEVEL (
  LEVEL_SEQ        NUMBER        NOT NULL,
  RUN_ID           VARCHAR2(64)  NOT NULL,
  CHUNK_ID         VARCHAR2(128) NOT NULL,
  STEP_NO          NUMBER(3),
  LVL              NUMBER(2),
  BATCH_NO         NUMBER(3),
  CANDIDATE_CNT    NUMBER(6),     -- 이 레벨에서 비교 대상이었던 후보 수
  RETURNED_CNT     NUMBER(5),     -- 모델이 돌려준 수
  SURVIVED_CNT     NUMBER(5),     -- 임계값을 통과해 다음 단계로 넘어간 수
  LLM_MODEL        VARCHAR2(64),
  PROMPT_TOKENS    NUMBER(8),
  COMPLETION_TOKENS NUMBER(8),
  LATENCY_MS       NUMBER(8),
  RESULT_STATUS    VARCHAR2(16),  -- OK / PRUNED / RETRIED / FAILED
  ERR_MSG          VARCHAR2(2000),
  REG_TM           DATE,
  CONSTRAINT PK_BQX_RUN_LEVEL PRIMARY KEY (LEVEL_SEQ)
);

CREATE INDEX IX_BQX_RUN_LEVEL_CHUNK ON BQX_RUN_LEVEL (RUN_ID, CHUNK_ID, STEP_NO);

-------------------------------------------------------------------------------
-- 각 레벨에서 모델이 돌려준 후보와 점수.
-- 비교 대상 전체가 아니라 반환된 상위 N 개만 남긴다. 전건을 채점시키면 출력
-- 토큰이 후보 수에 비례해 늘고 그것이 그대로 배치 시간이 된다. 비교 대상이
-- 몇 건이었는지는 BQX_RUN_LEVEL.CANDIDATE_CNT 로 확인한다.
-------------------------------------------------------------------------------
CREATE TABLE BQX_RUN_CANDIDATE (
  CAND_SEQ      NUMBER        NOT NULL,
  RUN_ID        VARCHAR2(64)  NOT NULL,
  CHUNK_ID      VARCHAR2(128) NOT NULL,
  STEP_NO       NUMBER(3),
  LVL           NUMBER(2),
  BQDOMAIN_KEY  VARCHAR2(20),
  BQDOMAIN_NM   VARCHAR2(300),
  NAME_PATH     VARCHAR2(2000),
  SCORE         NUMBER(5,4),
  RANK_NO       NUMBER(4),
  SURVIVED_YN   VARCHAR2(1),   -- 임계값을 넘어 다음 단계로 갔는가
  IS_FINAL_YN   VARCHAR2(1),   -- 이 청크의 최종 결과에 포함됐는가
  RATIONALE     VARCHAR2(1000),
  REG_TM        DATE,
  CONSTRAINT PK_BQX_RUN_CANDIDATE PRIMARY KEY (CAND_SEQ)
);

CREATE INDEX IX_BQX_RUN_CAND_CHUNK ON BQX_RUN_CANDIDATE (RUN_ID, CHUNK_ID, STEP_NO);
CREATE INDEX IX_BQX_RUN_CAND_BQ    ON BQX_RUN_CANDIDATE (RUN_ID, BQDOMAIN_KEY);

-------------------------------------------------------------------------------
-- 시퀀스
-------------------------------------------------------------------------------
CREATE SEQUENCE SEQ_BQX_RUN_LEVEL     START WITH 1 INCREMENT BY 1 NOCACHE;
CREATE SEQUENCE SEQ_BQX_RUN_CANDIDATE START WITH 1 INCREMENT BY 1 NOCACHE;
