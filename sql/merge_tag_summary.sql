MERGE INTO MIP_CHUNK_TAG_SUMMARY target
USING (SELECT :chunk_id AS CHUNK_ID FROM dual) source
   ON (target.CHUNK_ID = source.CHUNK_ID)
WHEN MATCHED THEN UPDATE SET
     target.TAGGING_STATUS = :status,
     target.BQDOMAIN_KEYS = :bqdomain_keys_csv,
     target.LV1_BQDOMAIN_KEYS = :lv1_bqdomain_keys_csv,
     target.TARGET_KEYWORDS = :target_keywords_json,
     target.BQ_TAG_DETAILS = :bq_tag_details_json,
     target.BQ_COUNT = :bq_count,
     target.KEYWORD_COUNT = :keyword_count,
     target.LLM_CALL_CNT = :llm_call_count,
     target.RETRY_CNT = :retry_count,
     target.TAGGED_TM = :tagged_at,
     target.CHG_ID = :chg_id,
     target.CHG_TM = SYSDATE
WHEN NOT MATCHED THEN INSERT
    (CHUNK_ID, TAGGING_STATUS, BQDOMAIN_KEYS, LV1_BQDOMAIN_KEYS,
     TARGET_KEYWORDS, BQ_TAG_DETAILS, BQ_COUNT, KEYWORD_COUNT,
     LLM_CALL_CNT, RETRY_CNT, TAGGED_TM, REG_ID, REG_TM)
VALUES
    (:chunk_id, :status, :bqdomain_keys_csv, :lv1_bqdomain_keys_csv,
     :target_keywords_json, :bq_tag_details_json, :bq_count, :keyword_count,
     :llm_call_count, :retry_count, :tagged_at, :reg_id, SYSDATE)
