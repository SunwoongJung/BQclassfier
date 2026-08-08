-- Reference DDL for the batch-snapshot result schema.
-- Not loaded by the pipeline (it holds multiple statements and DDL, which the
-- pipeline SQL validator rejects). Adapt names to the real schema before running.
--
-- Every result row is scoped by BATCH_ID. A run never reads or overwrites
-- another run's rows, because the chunk population can differ between runs.

ALTER TABLE MIP_CHUNK_BQ_TAG          ADD (BATCH_ID VARCHAR2(64));
ALTER TABLE MIP_CHUNK_TARGET_KEYWORD  ADD (BATCH_ID VARCHAR2(64));
ALTER TABLE MIP_CHUNK_TAG_SUMMARY     ADD (BATCH_ID VARCHAR2(64));

CREATE INDEX IX_MIP_CHUNK_BQ_TAG_BATCH   ON MIP_CHUNK_BQ_TAG (BATCH_ID, CHUNK_ID);
CREATE INDEX IX_MIP_CHUNK_TAG_SUMM_BATCH ON MIP_CHUNK_TAG_SUMMARY (BATCH_ID, CHUNK_ID);

-- Shortlisted paths and what happened to each one. Rejected rows are the point:
-- MIP_CHUNK_BQ_TAG only keeps accepted tags, so it cannot answer why a tag was
-- not applied.
CREATE TABLE MIP_CHUNK_BQ_CANDIDATE (
  CAND_SEQ             NUMBER          NOT NULL,
  BATCH_ID             VARCHAR2(64)    NOT NULL,
  CHUNK_ID             VARCHAR2(128)   NOT NULL,
  BQDOMAIN_KEY         VARCHAR2(100)   NOT NULL,
  BQDOMAIN_NM          VARCHAR2(200),
  NAME_PATH            VARCHAR2(2000),
  RANK_NO              NUMBER(3),
  SELECT_SCORE         NUMBER(5,4),
  CONFIRM_SCORE        NUMBER(5,4),
  ACCEPTED_YN          VARCHAR2(1),
  REJECT_REASON        VARCHAR2(30),
  EVIDENCE             CLOB,
  RATIONALE            VARCHAR2(1000),
  EVIDENCE_VERIFIED_YN VARCHAR2(1),
  REG_TM               DATE,
  CONSTRAINT PK_MIP_CHUNK_BQ_CANDIDATE PRIMARY KEY (CAND_SEQ)
);

CREATE INDEX IX_MIP_CHUNK_BQ_CAND_BATCH ON MIP_CHUNK_BQ_CANDIDATE (BATCH_ID, CHUNK_ID);
CREATE INDEX IX_MIP_CHUNK_BQ_CAND_BQ    ON MIP_CHUNK_BQ_CANDIDATE (BATCH_ID, BQDOMAIN_KEY);

-- Reviewer verdicts. Scoped by BATCH_ID like everything else, so a verdict never
-- leaks into a run that judged a different chunk population.
CREATE TABLE MIP_CHUNK_TAG_REVIEW (
  BATCH_ID     VARCHAR2(64)  NOT NULL,
  CHUNK_ID     VARCHAR2(128) NOT NULL,
  BQDOMAIN_KEY VARCHAR2(100) NOT NULL,
  VERDICT      VARCHAR2(16)  NOT NULL,
  REVIEWER_ID  VARCHAR2(50),
  COMMENTS     VARCHAR2(2000),
  REVIEWED_TM  DATE,
  CONSTRAINT PK_MIP_CHUNK_TAG_REVIEW PRIMARY KEY (BATCH_ID, CHUNK_ID, BQDOMAIN_KEY)
);

CREATE SEQUENCE SEQ_MIP_CHUNK_BQ_CANDIDATE START WITH 1 INCREMENT BY 1 NOCACHE;
