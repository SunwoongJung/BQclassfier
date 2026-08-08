-- ROWNUM 은 ORDER BY 보다 먼저 적용된다. 정렬을 인라인 뷰 안에 두지 않으면
-- 같은 limit 으로 두 번 실행해도 서로 다른 청크 집합이 나와, 실행 간 결과를
-- 비교할 수 없게 된다.
SELECT *
  FROM (SELECT c.CHUNK_ID    AS CHUNK_ID,
               c.DOC_ID      AS DOC_ID,
               c.SOURCE_TYPE AS SOURCE_TYPE,
               c.CHUNK_TEXT  AS CHUNK_TEXT
          FROM ING_DOCUMENT_CHUNKS c
         WHERE (:chunk_id IS NULL OR c.CHUNK_ID = :chunk_id)
         ORDER BY c.CHUNK_ID)
 WHERE (:limit IS NULL OR ROWNUM <= :limit)
