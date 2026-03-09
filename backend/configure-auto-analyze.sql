-- Autovacuum tuning for the messages table
-- The default autovacuum thresholds (20% of rows) are too high for a table
-- with 100M+ rows -- autovacuum would almost never trigger.
-- This script adjusts them to keep statistics fresh with continuous ingestion.
--
-- These settings are also applied automatically by setup_database.sql.
-- Use this script to re-apply them on an existing database.
--
-- Run with: psql -U extract_user -d extract_messages -f configure-auto-analyze.sql


-- 1. Current configuration
SELECT relname, reloptions
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relname = 'messages';


-- 2. Current statistics
SELECT
    relname,
    n_live_tup        AS live_rows,
    n_dead_tup        AS dead_rows,
    last_autoanalyze,
    last_autovacuum
FROM pg_stat_user_tables
WHERE relname = 'messages';


-- 3. Apply tuned thresholds
--    autovacuum_analyze_scale_factor = 0.01  -> trigger ANALYZE after 1% new rows (vs default 10%)
--    autovacuum_analyze_threshold    = 10000 -> minimum 10k new rows before triggering
--    autovacuum_vacuum_scale_factor  = 0.05  -> trigger VACUUM after 5% dead rows
--    autovacuum_vacuum_threshold     = 50000 -> minimum 50k dead rows before triggering
ALTER TABLE messages SET (
    autovacuum_analyze_scale_factor = 0.01,
    autovacuum_analyze_threshold    = 10000,
    autovacuum_vacuum_scale_factor  = 0.05,
    autovacuum_vacuum_threshold     = 50000
);


-- 4. Run ANALYZE immediately to initialize planner statistics
ANALYZE messages;


-- 5. Verify new configuration
SELECT relname, reloptions
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relname = 'messages';
