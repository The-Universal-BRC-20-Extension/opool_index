-- Search performance optimization steps
-- Run after all indexes are VALID to ensure the query planner uses them
-- Run with: psql -U extract_user -d extract_messages -f optimize-search-performance.sql


-- 1. Verify GIN/trigram indexes are valid
SELECT
    i.relname AS index_name,
    CASE WHEN idx.indisvalid THEN 'VALID' ELSE 'INVALID' END AS status
FROM pg_index idx
JOIN pg_class i ON i.oid = idx.indexrelid
JOIN pg_class t ON t.oid = idx.indrelid
JOIN pg_namespace n ON n.oid = i.relnamespace
WHERE n.nspname = 'public'
  AND t.relname = 'messages'
  AND (i.relname LIKE '%trgm%' OR i.relname LIKE '%gin%')
ORDER BY i.relname;


-- 2. Refresh query planner statistics
-- This is required for the planner to choose indexes over sequential scans.
-- On a large table this can take several minutes.
ANALYZE messages;


-- 3. Verify updated statistics
SELECT
    relname,
    n_live_tup AS row_count,
    last_analyze,
    CASE
        WHEN last_analyze > NOW() - INTERVAL '1 hour' THEN 'RECENT'
        ELSE 'AGING'
    END AS status
FROM pg_stat_user_tables
WHERE schemaname = 'public' AND relname = 'messages';


-- 4. Performance test: combined search (matches API query pattern)
EXPLAIN (ANALYZE, BUFFERS, VERBOSE)
SELECT * FROM messages
WHERE decoded_text ILIKE '%pool%' OR raw_data_hex ILIKE '%pool%'
ORDER BY op_return_number DESC
LIMIT 20;


-- 5. Current planner settings
SHOW enable_seqscan;
SHOW enable_bitmapscan;
SHOW random_page_cost;
SHOW effective_cache_size;
SHOW work_mem;


-- If the planner still chooses Seq Scan after ANALYZE:
-- a) Confirm pg_trgm extension is installed (SELECT * FROM pg_extension WHERE extname = 'pg_trgm')
-- b) Confirm the search term is at least 2 characters
-- c) Test with planner hint (for debugging only, do not use in production):
--    SET enable_seqscan = OFF;
--    EXPLAIN ANALYZE SELECT * FROM messages WHERE decoded_text ILIKE '%pool%' LIMIT 20;
--    SET enable_seqscan = ON;
