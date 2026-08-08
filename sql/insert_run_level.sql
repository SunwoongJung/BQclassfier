INSERT INTO BQX_RUN_LEVEL
    (LEVEL_SEQ, RUN_ID, CHUNK_ID, STEP_NO, LVL, BATCH_NO,
     CANDIDATE_CNT, RETURNED_CNT, SURVIVED_CNT, LLM_MODEL,
     PROMPT_TOKENS, COMPLETION_TOKENS, LATENCY_MS, RESULT_STATUS, ERR_MSG, REG_TM)
VALUES
    (SEQ_BQX_RUN_LEVEL.NEXTVAL, :run_id, :chunk_id, :step_no, :lvl, :batch_no,
     :candidate_cnt, :returned_cnt, :survived_cnt, :llm_model,
     :prompt_tokens, :completion_tokens, :latency_ms, :result_status, :err_msg, SYSDATE)
