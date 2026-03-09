-- Utility queries for monitoring the messages table and its indexes
-- Run these directly in psql against the extract_messages database


-- Table and index sizes
SELECT
    item,
    size
FROM (
    SELECT
        'Table messages' AS item,
        pg_size_pretty(pg_relation_size('messages')) AS size,
        1 AS sort_order,
        pg_relation_size('messages') AS size_bytes
    UNION ALL
    SELECT
        'Index: ' || indexrelname,
        pg_size_pretty(pg_relation_size(indexrelid)),
        2,
        pg_relation_size(indexrelid)
    FROM pg_stat_user_indexes
    WHERE schemaname = 'public' AND relname = 'messages'
) AS combined
ORDER BY sort_order, size_bytes DESC;


-- GIN/trigram index build status (useful while indexes are being created)
SELECT
    i.relname AS index_name,
    CASE
        WHEN idx.indisvalid THEN 'VALID'
        WHEN idx.indisready THEN 'VALIDATING'
        ELSE 'IN PROGRESS'
    END AS status,
    pg_size_pretty(pg_relation_size(i.oid)) AS size
FROM pg_index idx
JOIN pg_class i ON i.oid = idx.indexrelid
JOIN pg_class t ON t.oid = idx.indrelid
JOIN pg_namespace n ON n.oid = i.relnamespace
WHERE n.nspname = 'public'
  AND t.relname = 'messages'
  AND i.relname IN ('idx_decoded_text_trgm', 'idx_raw_data_hex_trgm',
                    'idx_decoded_text_gin', 'idx_raw_data_hex_gin')
ORDER BY i.relname;


-- All index tracking (size + validity)
SELECT
    schemaname,
    relname AS tablename,
    indexrelname AS indexname,
    pg_size_pretty(pg_relation_size(indexrelid)) AS current_size,
    pg_relation_size(indexrelid) AS size_bytes
FROM pg_stat_user_indexes
WHERE schemaname = 'public'
  AND relname = 'messages'
ORDER BY size_bytes DESC;


-- Active queries (useful to monitor long-running index builds)
SELECT
    pid,
    usename,
    application_name,
    state,
    query_start,
    state_change,
    LEFT(query, 80) AS query
FROM pg_stat_activity
WHERE state = 'active'
ORDER BY query_start;


-- Quick search test to verify trigram index usage
EXPLAIN ANALYZE
SELECT * FROM messages
WHERE decoded_text ILIKE '%test%'
LIMIT 10;
