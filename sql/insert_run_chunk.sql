INSERT INTO BQX_RUN_CHUNK
    (RUN_ID, CHUNK_ID, STATUS, FINAL_KEYS, FINAL_JSON,
     LLM_CALL_CNT, PROMPT_TOKENS, COMPLETION_TOKENS, ELAPSED_MS, ERR_MSG, REG_TM)
VALUES
    (:run_id, :chunk_id, :status, :final_keys, :final_json,
     :llm_call_cnt, :prompt_tokens, :completion_tokens, :elapsed_ms, :err_msg, SYSDATE)
