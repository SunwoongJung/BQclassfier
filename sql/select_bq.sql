-- One row per terminal BQ path. The view already flattens the ancestor chain,
-- so LV1_KEY / LV1_NM / NAME_PATH are read directly and no tree is rebuilt.
-- The view is already filtered to active domains, so there is no USE_YN predicate.
-- PRTL_BQDOMAIN is joined only for the descriptions the classifier prompt needs.
SELECT h.BQDOMAIN_KEY AS BQ_KEY,
       h.BQDOMAIN_NM  AS BQ_NAME,
       h.LEAF         AS BQ_LEAF_NM,
       h.LV1_KEY      AS BQ_LV1_KEY,
       h.LV1_NM       AS BQ_LV1_NM,
       h.NAME_PATH    AS BQ_NAME_PATH,
       d.ADD_INFO     AS BQ_ADD_INFO,
       d.CAT_001      AS BQ_CATEGORY
  FROM VUI_BQDOMAIN_HGIERARCHY h
  LEFT JOIN PRTL_BQDOMAIN d
    ON d.BQDOMAIN_KEY = h.BQDOMAIN_KEY
 ORDER BY h.LVL, h.BQDOMAIN_KEY
