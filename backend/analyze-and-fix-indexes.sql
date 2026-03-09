-- Full analysis of all indexes on the messages table
-- Useful after initial index creation or when investigating slow queries
-- Run with: psql -U extract_user -d extract_messages -f analyze-and-fix-indexes.sql


-- 1. Status and size of all indexes on messages
SELECT
    i.relname AS index_name,
    CASE
        WHEN idx.indisprimary THEN 'PRIMARY KEY'
        WHEN idx.indisunique  THEN 'UNIQUE'
        ELSE 'INDEX'
    END AS type,
    CASE
        WHEN idx.indisvalid THEN 'VALID'
        WHEN idx.indisready THEN 'VALIDATING'
        ELSE 'INVALID'
    END AS status,
    pg_size_pretty(pg_relation_size(i.oid)) AS size
FROM pg_index idx
JOIN pg_class i ON i.oid = idx.indexrelid
JOIN pg_class t ON t.oid = idx.indrelid
JOIN pg_namespace n ON n.oid = i.relnamespace
WHERE n.nspname = 'public'
  AND t.relname = 'messages'
ORDER BY
    CASE WHEN idx.indisvalid THEN 1 ELSE 2 END,
    pg_relation_size(i.oid) DESC;


-- 2. Installed PostgreSQL extensions
SELECT extname AS extension, extversion AS version
FROM pg_extension
WHERE extname IN ('pg_trgm', 'btree_gin');


-- 3. Table statistics and ANALYZE freshness
SELECT
    relname,
    n_live_tup        AS live_rows,
    n_dead_tup        AS dead_rows,
    last_vacuum,
    last_autovacuum,
    last_analyze,
    last_autoanalyze,
    CASE
        WHEN last_analyze IS NULL AND last_autoanalyze IS NULL THEN 'NEVER ANALYZED'
        WHEN GREATEST(last_analyze, last_autoanalyze) > NOW() - INTERVAL '1 day' THEN 'OK'
        ELSE 'STALE'
    END AS analyze_status
FROM pg_stat_user_tables
WHERE schemaname = 'public' AND relname = 'messages';


-- 4. Test index usage on a real search (like the API uses)
EXPLAIN (ANALYZE, BUFFERS, VERBOSE)
SELECT COUNT(*) FROM messages
WHERE decoded_text ILIKE '%pool%';


-- 5. Active CREATE INDEX processes (useful during index build)
SELECT
    pid,
    state,
    wait_event_type,
    query_start,
    NOW() - query_start AS duration,
    LEFT(query, 100) AS query
FROM pg_stat_activity
WHERE query LIKE '%CREATE INDEX%'
ORDER BY query_start;


-- Next steps if issues are found:
-- - INVALID index: DROP INDEX <name>; then re-run the CREATE INDEX from setup_database.sql
-- - STALE stats:   ANALYZE messages;
-- - Index not used: verify pg_trgm extension is installed and ANALYZE has been run
