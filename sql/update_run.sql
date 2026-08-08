UPDATE BQX_RUN
   SET FINISHED_TM        = :finished_tm,
       CHUNK_CNT          = :chunk_cnt,
       TAGGED_CNT         = :tagged_cnt,
       UNTAGGED_CNT       = :untagged_cnt,
       FAILED_CNT         = :failed_cnt,
       TOTAL_LLM_CALL_CNT = :total_llm_call_cnt,
       STATUS             = :status,
       ERR_MSG            = :err_msg
 WHERE RUN_ID = :run_id
