INSERT INTO MIP_BQ_TAGGING_LOG
    (LOG_SEQ, BATCH_ID, CHUNK_ID, NODE_BQDOMAIN_KEY, NODE_DEPTH,
     NODE_TYPE, LLM_MODEL, PROMPT_TOKENS, COMPLETION_TOKENS,
     LATENCY_MS, RESULT_STATUS, RELEVANCE_SCORE, ERR_MSG)
VALUES
    (SEQ_MIP_BQ_TAGGING_LOG.NEXTVAL, :batch_id, :chunk_id,
     :node_bqdomain_key, :node_depth, :node_type, :llm_model,
     :prompt_tokens, :completion_tokens, :latency_ms,
     :result_status, :relevance_score, :error_message)
