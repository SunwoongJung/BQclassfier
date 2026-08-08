MERGE INTO MIP_CHUNK_TAG_REVIEW target
USING (SELECT :batch_id AS BATCH_ID, :chunk_id AS CHUNK_ID,
              :bqdomain_key AS BQDOMAIN_KEY FROM dual) source
   ON (target.BATCH_ID = source.BATCH_ID
   AND target.CHUNK_ID = source.CHUNK_ID
   AND target.BQDOMAIN_KEY = source.BQDOMAIN_KEY)
WHEN MATCHED THEN UPDATE SET
     target.VERDICT = :verdict,
     target.REVIEWER_ID = :reviewer_id,
     target.COMMENTS = :comments,
     target.REVIEWED_TM = SYSDATE
WHEN NOT MATCHED THEN INSERT
    (BATCH_ID, CHUNK_ID, BQDOMAIN_KEY, VERDICT, REVIEWER_ID, COMMENTS, REVIEWED_TM)
VALUES
    (:batch_id, :chunk_id, :bqdomain_key, :verdict, :reviewer_id, :comments, SYSDATE)
