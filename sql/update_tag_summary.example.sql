UPDATE MIP_CHUNK_TAG_SUMMARY
   SET TAGGING_STATUS = :status,
       BQDOMAIN_KEYS = :bqdomain_keys_csv,
       LV1_BQDOMAIN_KEYS = :lv1_bqdomain_keys_csv,
       TARGET_KEYWORDS = :target_keywords_json,
       BQ_TAG_DETAILS = :bq_tag_details_json,
       BQ_COUNT = :bq_count,
       KEYWORD_COUNT = :keyword_count,
       LLM_CALL_CNT = :llm_call_count,
       RETRY_CNT = :retry_count,
       TAGGED_TM = :tagged_at,
       CHG_ID = :chg_id,
       CHG_TM = SYSDATE
 WHERE CHUNK_ID = :chunk_id
