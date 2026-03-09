-- ============================================================================
-- SQL script to configure the Extract Messages Minimal database
-- ============================================================================
-- This script creates the database and tables required for
-- extracting and storing OP_RETURN messages from the Bitcoin blockchain.
--
-- Database: extract_messages (default, configurable via DB_NAME in config.py)
-- PostgreSQL required: 13+
-- ============================================================================

-- ----------------------------------------------------------------------------
-- 1. Database creation
-- ----------------------------------------------------------------------------
-- Note: This command must be executed as PostgreSQL superuser
-- or with appropriate privileges. If the database already exists, this command
-- will fail silently (you can ignore the error).

-- To create the database, run as superuser:
-- CREATE DATABASE extract_messages
--     WITH 
--     OWNER = user
--     ENCODING = 'UTF8'
--     LC_COLLATE = 'en_US.UTF-8'
--     LC_CTYPE = 'en_US.UTF-8'
--     TEMPLATE = template0;

-- Or use psql:
-- psql -U postgres -c "CREATE DATABASE extract_messages OWNER user;"

-- ----------------------------------------------------------------------------
-- 2. Database connection
-- ----------------------------------------------------------------------------
-- Ensure you are connected to the database before executing the rest
-- of the script:
-- \c extract_messages

-- ============================================================================
-- 3. Table creation
-- ============================================================================

-- ----------------------------------------------------------------------------
-- Table: processed_blocks
-- Description: Tracks processed blocks in the extraction system
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS processed_blocks (
    height INTEGER NOT NULL PRIMARY KEY,
    block_hash VARCHAR(64) NOT NULL,
    op_return_count INTEGER NOT NULL DEFAULT 0,
    op_return_decoded_count INTEGER NOT NULL DEFAULT 0,
    processed_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    timestamp TIMESTAMP WITH TIME ZONE
);

-- Index for improved performance
CREATE INDEX IF NOT EXISTS idx_processed_blocks_block_hash ON processed_blocks(block_hash);
CREATE INDEX IF NOT EXISTS idx_processed_blocks_timestamp ON processed_blocks(timestamp);

-- Column comments
COMMENT ON TABLE processed_blocks IS 'Tracks processed blocks in the extraction system';
COMMENT ON COLUMN processed_blocks.height IS 'Block height';
COMMENT ON COLUMN processed_blocks.block_hash IS 'Block hash';
COMMENT ON COLUMN processed_blocks.op_return_count IS 'Total number of OP_RETURN outputs found in the block';
COMMENT ON COLUMN processed_blocks.op_return_decoded_count IS 'Number of OP_RETURN outputs successfully decoded';
COMMENT ON COLUMN processed_blocks.processed_at IS 'Block processing timestamp';
COMMENT ON COLUMN processed_blocks.timestamp IS 'Bitcoin block timestamp';

-- ----------------------------------------------------------------------------
-- Table: messages
-- Description: OP_RETURN messages extracted from the Bitcoin blockchain
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS messages (
    id SERIAL PRIMARY KEY,
    op_return_number BIGINT NOT NULL UNIQUE,
    txid VARCHAR(64) NOT NULL,
    vout_index INTEGER NOT NULL,
    block_height INTEGER NOT NULL,
    block_hash VARCHAR(64) NOT NULL,
    tx_index INTEGER NOT NULL,
    timestamp TIMESTAMP WITH TIME ZONE NOT NULL,
    raw_data_hex TEXT NOT NULL,
    data_size INTEGER NOT NULL,
    decoded_text TEXT,
    is_human_readable BOOLEAN NOT NULL DEFAULT FALSE,
    mime_type VARCHAR(100),
    encoding VARCHAR(50),
    protocol VARCHAR(50),
    creator_address VARCHAR(100),
    owner_address VARCHAR(100),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

-- Standard indexes for frequent queries
CREATE INDEX IF NOT EXISTS idx_messages_block_height ON messages(block_height);
CREATE INDEX IF NOT EXISTS idx_messages_timestamp ON messages(timestamp);
CREATE INDEX IF NOT EXISTS idx_messages_is_human_readable ON messages(is_human_readable);
CREATE INDEX IF NOT EXISTS idx_messages_mime_type ON messages(mime_type);
CREATE INDEX IF NOT EXISTS idx_messages_protocol ON messages(protocol);
CREATE INDEX IF NOT EXISTS idx_messages_creator_address ON messages(creator_address);
CREATE INDEX IF NOT EXISTS idx_messages_owner_address ON messages(owner_address);

-- Composite index for frequent queries
CREATE INDEX IF NOT EXISTS idx_messages_block_height_timestamp ON messages(block_height, timestamp);

-- ----------------------------------------------------------------------------
-- Full-text search indexes (required for API search performance)
-- WARNING: These indexes take significant time to build on a large dataset
-- (several hours on 100M+ rows). Run in a maintenance window.
-- ----------------------------------------------------------------------------

-- Enable pg_trgm extension (required for trigram indexes)
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- GIN tsvector indexes for full-text search (@@, to_tsquery)
CREATE INDEX IF NOT EXISTS idx_decoded_text_gin
    ON messages USING GIN (to_tsvector('english', COALESCE(decoded_text, '')));
CREATE INDEX IF NOT EXISTS idx_raw_data_hex_gin
    ON messages USING GIN (to_tsvector('english', COALESCE(raw_data_hex, '')));

-- GIN trigram indexes for ILIKE / substring search (used by the API)
-- These are the primary search indexes used at query time
CREATE INDEX IF NOT EXISTS idx_decoded_text_trgm
    ON messages USING GIN (decoded_text gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_raw_data_hex_trgm
    ON messages USING GIN (raw_data_hex gin_trgm_ops);

-- ----------------------------------------------------------------------------
-- Autovacuum tuning for the messages table
-- Adjusts thresholds for a high-volume append-only workload
-- ----------------------------------------------------------------------------
ALTER TABLE messages SET (
    autovacuum_analyze_scale_factor = 0.01,
    autovacuum_analyze_threshold    = 10000,
    autovacuum_vacuum_scale_factor  = 0.05,
    autovacuum_vacuum_threshold     = 50000
);

-- Table comments
COMMENT ON TABLE messages IS 'OP_RETURN messages extracted from the Bitcoin blockchain';

-- Column comments
COMMENT ON COLUMN messages.id IS 'Unique message identifier';
COMMENT ON COLUMN messages.op_return_number IS 'Sequential OP_RETURN number since block 0';
COMMENT ON COLUMN messages.txid IS 'Bitcoin transaction identifier';
COMMENT ON COLUMN messages.vout_index IS 'OP_RETURN output index in the transaction';
COMMENT ON COLUMN messages.block_height IS 'Block height';
COMMENT ON COLUMN messages.block_hash IS 'Block hash';
COMMENT ON COLUMN messages.tx_index IS 'Transaction index in the block (0-based, coinbase = 0)';
COMMENT ON COLUMN messages.timestamp IS 'Bitcoin block timestamp';
COMMENT ON COLUMN messages.raw_data_hex IS 'Raw OP_RETURN data in hexadecimal';
COMMENT ON COLUMN messages.data_size IS 'Data size in bytes';
COMMENT ON COLUMN messages.decoded_text IS 'Decoded text if human-readable (UTF-8)';
COMMENT ON COLUMN messages.is_human_readable IS 'Indicates whether the message is human-readable';
COMMENT ON COLUMN messages.mime_type IS 'Detected MIME type (e.g. text/plain, application/json, image/png)';
COMMENT ON COLUMN messages.encoding IS 'Detected encoding (UTF-8, ASCII, etc.)';
COMMENT ON COLUMN messages.protocol IS 'Detected protocol/asset type (e.g. omni, ord, brc-20, stamp)';
COMMENT ON COLUMN messages.creator_address IS 'First input address (vin[0]) - OP_RETURN creator';
COMMENT ON COLUMN messages.owner_address IS 'First output address after OP_RETURN (vout[op_return_index + 1]) - owner, may be NULL';
COMMENT ON COLUMN messages.created_at IS 'Record creation timestamp';

-- ============================================================================
-- 4. Verification
-- ============================================================================

-- Display created tables
SELECT 
    table_name,
    table_type
FROM information_schema.tables
WHERE table_schema = 'public'
ORDER BY table_name;

-- Display created indexes
SELECT 
    tablename,
    indexname,
    indexdef
FROM pg_indexes
WHERE schemaname = 'public'
ORDER BY tablename, indexname;

-- ============================================================================
-- End of script
-- ============================================================================

