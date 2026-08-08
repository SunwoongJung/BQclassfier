INSERT INTO BQX_RUN
    (RUN_ID, STARTED_TM, DIRECTION, SCORE_THRESHOLD, TOP_N,
     MAX_CANDIDATES_PER_CALL, LLM_MODEL, PROMPT_TEXT,
     HIERARCHY_GENERATED_TM, HIERARCHY_NODE_CNT, HIERARCHY_MAX_LVL,
     CHUNK_CNT, STATUS, REG_TM)
VALUES
    (:run_id, :started_tm, :direction, :score_threshold, :top_n,
     :max_candidates_per_call, :llm_model, :prompt_text,
     :hierarchy_generated_tm, :hierarchy_node_cnt, :hierarchy_max_lvl,
     :chunk_cnt, :status, SYSDATE)
