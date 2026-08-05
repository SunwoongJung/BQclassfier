MERGE INTO MIP_CHUNK_TAG_SUMMARY target
USING (SELECT :chunk_id AS CHUNK_ID FROM dual) source
   ON (target.CHUNK_ID = source.CHUNK_ID)
WHEN MATCHED THEN UPDATE SET
     target.TAGGING_STATUS = :status,
     target.LLM_CALL_COUNT = :llm_call_count,
     target.TAGGED_AT = :tagged_at,
     target.ERROR_MESSAGE = :error
WHEN NOT MATCHED THEN INSERT
    (CHUNK_ID, TAGGING_STATUS, LLM_CALL_COUNT, TAGGED_AT, ERROR_MESSAGE)
VALUES
    (:chunk_id, :status, :llm_call_count, :tagged_at, :error)
