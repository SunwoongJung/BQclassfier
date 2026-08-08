INSERT INTO MIP_CHUNK_BQ_CANDIDATE
    (CAND_SEQ, BATCH_ID, CHUNK_ID, BQDOMAIN_KEY, BQDOMAIN_NM, NAME_PATH,
     RANK_NO, SELECT_SCORE, CONFIRM_SCORE, ACCEPTED_YN, REJECT_REASON,
     EVIDENCE, RATIONALE, EVIDENCE_VERIFIED_YN, REG_TM)
VALUES
    (SEQ_MIP_CHUNK_BQ_CANDIDATE.NEXTVAL, :batch_id, :chunk_id, :bq_key, :bq_name, :name_path,
     :rank_no, :select_score, :confirm_score, :accepted_yn, :reject_reason,
     :evidence_json, :rationale, :evidence_verified_yn, SYSDATE)
