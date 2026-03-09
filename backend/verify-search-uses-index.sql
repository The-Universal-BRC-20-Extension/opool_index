-- Verify that search queries use the trigram indexes (idx_decoded_text_trgm, idx_raw_data_hex_trgm)
-- Run with: psql -U extract_user -d extract_messages -f verify-search-uses-index.sql
--
-- Expected output for each EXPLAIN:
--   "Bitmap Index Scan on idx_decoded_text_trgm"  -> index is being used (good)
--   "BitmapOr"                                     -> both indexes used in parallel (optimal)
--   "Seq Scan"                                     -> index not used; run ANALYZE messages; first


-- 1. Check index existence and validity
SELECT
    i.relname AS index_name,
    CASE
        WHEN idx.indisvalid THEN 'VALID'
        WHEN idx.indisready THEN 'VALIDATING'
        ELSE 'INVALID'
    END AS status,
    pg_size_pretty(pg_relation_size(i.oid)) AS size
FROM pg_index idx
JOIN pg_class i ON i.oid = idx.indexrelid
JOIN pg_class t ON t.oid = idx.indrelid
WHERE t.relname = 'messages'
  AND i.relname IN ('idx_decoded_text_trgm', 'idx_raw_data_hex_trgm');


-- 2. Test the combined search used by the API (both columns, LIMIT)
EXPLAIN (ANALYZE, BUFFERS, VERBOSE)
SELECT * FROM messages
WHERE (
    decoded_text ILIKE '%pool%' OR
    raw_data_hex ILIKE '%pool%'
)
ORDER BY op_return_number DESC
LIMIT 20;


-- 3. Test decoded_text only
EXPLAIN (ANALYZE, BUFFERS, VERBOSE)
SELECT * FROM messages
WHERE decoded_text ILIKE '%pool%'
ORDER BY op_return_number DESC
LIMIT 20;


-- 4. Test raw_data_hex only
EXPLAIN (ANALYZE, BUFFERS, VERBOSE)
SELECT * FROM messages
WHERE raw_data_hex ILIKE '%pool%'
ORDER BY op_return_number DESC
LIMIT 20;


-- 5. Table statistics (ANALYZE freshness)
SELECT
    relname,
    n_live_tup AS row_count,
    last_analyze,
    CASE
        WHEN last_analyze > NOW() - INTERVAL '1 hour' THEN 'RECENT'
        WHEN last_analyze > NOW() - INTERVAL '1 day'  THEN 'AGING'
        ELSE 'STALE - run ANALYZE messages'
    END AS analyze_status
FROM pg_stat_user_tables
WHERE schemaname = 'public' AND relname = 'messages';
