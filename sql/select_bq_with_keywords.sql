-- Same terminal-path source as select_bq.sql, plus Target Keywords.
-- Point sources.bq.sql_file at this file and restore the keyword_seqno and
-- keyword_name column mappings plus the not_deleted bind to re-enable keywords.
-- The keyword join repeats each BQ row once per keyword, and load_bq_leaves
-- folds the repeats back into one leaf.
SELECT h.BQDOMAIN_KEY AS BQ_KEY,
       h.BQDOMAIN_NM  AS BQ_NAME,
       h.LEAF         AS BQ_LEAF_NM,
       h.LV1_KEY      AS BQ_LV1_KEY,
       h.LV1_NM       AS BQ_LV1_NM,
       h.NAME_PATH    AS BQ_NAME_PATH,
       d.ADD_INFO     AS BQ_ADD_INFO,
       d.CAT_001      AS BQ_CATEGORY,
       k.BQDOMAIN_KEYWORD_SEQNO AS KEYWORD_SEQNO,
       k.BQDOMAIN_KEYWORD_NM    AS KEYWORD_NAME
  FROM VUI_BQDOMAIN_HGIERARCHY h
  LEFT JOIN PRTL_BQDOMAIN d
    ON d.BQDOMAIN_KEY = h.BQDOMAIN_KEY
  LEFT JOIN PRTL_BQDOMAIN_KEYWORD_MAPP m
    ON m.BQDOMAIN_KEY = h.BQDOMAIN_KEY
  LEFT JOIN PRTL_BQDOMAIN_KEYWORD k
    ON k.BQDOMAIN_KEYWORD_SEQNO = m.BQDOMAIN_KEYWORD_SEQNO
   AND NVL(k.DEL_YN, 'N') = :not_deleted
 ORDER BY h.LVL, h.BQDOMAIN_KEY, k.BQDOMAIN_KEYWORD_SEQNO
