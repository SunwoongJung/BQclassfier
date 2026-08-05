UPDATE MIP_CHUNK_TAG_SUMMARY
   SET TAGGING_STATUS = :status,
       LLM_CALL_COUNT = :llm_call_count,
       TAGGED_AT = :tagged_at,
       ERROR_MESSAGE = :error
 WHERE CHUNK_ID = :chunk_id
