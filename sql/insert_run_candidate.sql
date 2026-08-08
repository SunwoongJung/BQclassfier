INSERT INTO BQX_RUN_CANDIDATE
    (CAND_SEQ, RUN_ID, CHUNK_ID, STEP_NO, LVL,
     BQDOMAIN_KEY, BQDOMAIN_NM, NAME_PATH, SCORE, RANK_NO,
     SURVIVED_YN, IS_FINAL_YN, RATIONALE, REG_TM)
VALUES
    (SEQ_BQX_RUN_CANDIDATE.NEXTVAL, :run_id, :chunk_id, :step_no, :lvl,
     :bqdomain_key, :bqdomain_nm, :name_path, :score, :rank_no,
     :survived_yn, :is_final_yn, :rationale, SYSDATE)
