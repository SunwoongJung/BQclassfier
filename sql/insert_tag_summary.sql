INSERT INTO MIP_CHUNK_TAG_SUMMARY
    (BATCH_ID, CHUNK_ID, TAGGING_STATUS, BQDOMAIN_KEYS, LV1_BQDOMAIN_KEYS,
     TARGET_KEYWORDS, BQ_TAG_DETAILS, BQ_COUNT, KEYWORD_COUNT,
     LLM_CALL_CNT, RETRY_CNT, TAGGED_TM, REG_ID, REG_TM)
VALUES
    (:batch_id, :chunk_id, :status, :bqdomain_keys_csv, :lv1_bqdomain_keys_csv,
     :target_keywords_json, :bq_tag_details_json, :bq_count, :keyword_count,
     :llm_call_count, :retry_count, :tagged_at, :reg_id, SYSDATE)
