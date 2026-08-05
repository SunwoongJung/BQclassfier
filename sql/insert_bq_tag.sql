INSERT INTO MIP_CHUNK_BQ_TAG
    (CHUNK_ID, BQDOMAIN_KEY, BQDOMAIN_NM, LEAF_ENTITY_NM,
     RELEVANCE_SCORE, LV1_BQDOMAIN_KEY, LV1_BQDOMAIN_NM)
VALUES
    (:chunk_id, :bq_key, :bq_name, :leaf_name,
     :relevance_score, :lv1_key, :lv1_name)
