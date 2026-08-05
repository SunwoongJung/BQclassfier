INSERT INTO MIP_BQ_TAGGING_LOG
    (BATCH_ID, STARTED_AT, FINISHED_AT, SUMMARY_JSON)
VALUES
    (:batch_id, :started_at, :finished_at, :summary_json)
