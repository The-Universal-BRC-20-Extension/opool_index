# Backend API - OP_RETURN Indexer

Node.js/Express REST API that serves the indexed OP_RETURN data from PostgreSQL.

## Table of Contents

1. [Quick Start](#quick-start)
2. [Configuration](#configuration)
3. [API Endpoints](#api-endpoints)
4. [Database Indexes](#database-indexes)
5. [Performance Notes](#performance-notes)
6. [Troubleshooting](#troubleshooting)

---

## Quick Start

```bash
cd backend
npm install
cp env.example .env
# Edit .env with your PostgreSQL credentials
npm start
```

The server starts on port `3000` by default (`OP_RETURN_API_PORT` environment variable).

**Prerequisites**: PostgreSQL must be running with the `extract_messages` database initialized
via `setup_database.sql` (including GIN/trigram indexes -- see [Database Indexes](#database-indexes)).

---

## Configuration

All settings are read from `backend/.env`. Copy `env.example` to get started:

| Variable | Default | Description |
|---|---|---|
| `DB_HOST` | `localhost` | PostgreSQL host |
| `DB_PORT` | `5432` | PostgreSQL port |
| `DB_USER` | `extract_user` | PostgreSQL user |
| `DB_PASSWORD` | *(required)* | PostgreSQL password |
| `DB_NAME` | `extract_messages` | Database name |
| `OP_RETURN_API_PORT` | `3000` | HTTP server port |
| `NODE_ENV` | `production` | Environment (`production` hides error details) |

---

## API Endpoints

### `GET /api/v1/op-return/messages`

Returns a paginated list of OP_RETURN messages, with optional full-text search.

**Query parameters:**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `limit` | integer | `20` | Number of results (1–100) |
| `offset` | integer | `0` | Pagination offset (max 100,000) |
| `sort` | string | `newest` | Sort order: `newest` or `oldest` |
| `search` | string | *(none)* | Search term (minimum 2 characters) |

**Example:**
```bash
curl "http://localhost:3000/api/v1/op-return/messages?limit=10&search=hello"
```

**Response:**
```json
{
  "messages": [ { "op_return_number": 12345, "txid": "...", "decoded_text": "hello", ... } ],
  "total": 42,
  "limit": 10,
  "offset": 0,
  "sort": "newest"
}
```

---

### `GET /api/v1/op-return/:op_return_number`

Returns a single message by its sequential `op_return_number`.

```bash
curl "http://localhost:3000/api/v1/op-return/12345"
```

---

### `GET /api/v1/op-return/tx/:txid`

Returns the OP_RETURN message for a given Bitcoin transaction ID.

```bash
curl "http://localhost:3000/api/v1/op-return/tx/abc123...def456"
```

---

### `GET /api/v1/op-return/:op_return_number/preview`

Returns the raw binary content of a message with the correct `Content-Type` header.
For images, serves the binary directly. For human-readable text, serves `text/plain`.

```bash
curl "http://localhost:3000/api/v1/op-return/12345/preview" -o preview.png
```

---

### `GET /health`

Health check endpoint. Returns `200 OK` if the database connection is alive.

```json
{ "status": "ok", "database": "connected" }
```

---

## Database Indexes

Full-text search (`?search=...`) depends on two types of PostgreSQL indexes that must exist
on the `messages` table:

| Index | Type | Used for |
|---|---|---|
| `idx_decoded_text_trgm` | GIN trigram | `decoded_text ILIKE '%term%'` |
| `idx_raw_data_hex_trgm` | GIN trigram | `raw_data_hex ILIKE '%term%'` |
| `idx_decoded_text_gin` | GIN tsvector | Full-text `@@` queries |
| `idx_raw_data_hex_gin` | GIN tsvector | Full-text `@@` queries |

These indexes are created automatically by `setup_database.sql`. They require the
`pg_trgm` PostgreSQL extension.

**Build time**: On a dataset of 100M+ rows, these indexes take several hours to build.
The extractor daemon can continue running during index creation (non-blocking via `CREATE INDEX`).

### Verify indexes are active

```bash
psql -U extract_user -d extract_messages -f backend/verify-search-uses-index.sql
```

The output should show `Bitmap Index Scan on idx_decoded_text_trgm` in the `EXPLAIN` output,
not `Seq Scan`.

### If the query planner ignores the indexes

Run `ANALYZE messages;` to refresh the query planner statistics. This is safe to run
on a live database and typically takes a few minutes.

```bash
psql -U extract_user -d extract_messages -f backend/optimize-search-performance.sql
```

---

## Performance Notes

### Search query optimization

The API uses two PostgreSQL-specific techniques to keep searches fast on 100M+ rows:

1. **CTE pattern**: Search queries are wrapped in a `WITH filtered_messages AS (...)` CTE.
   This forces PostgreSQL to apply the trigram filter before sorting, rather than sorting
   first and filtering afterwards. Without this, a search with `ORDER BY op_return_number DESC`
   would scan the B-tree index on `op_return_number` (~20s on 192M rows) instead of using
   the trigram index (~100ms).

2. **`SET LOCAL enable_indexscan = off`**: Applied within a transaction for search queries.
   This hints the planner to prefer bitmap scans (used by GIN trigram indexes) over
   index scans (used by the B-tree index on `op_return_number`).

3. **Fast total count**: For unfiltered listings, `COUNT(*)` on 192M rows takes ~8 seconds.
   The API instead reads the estimate from `pg_class.reltuples`, which returns instantly
   and is accurate to within ~1% after `ANALYZE`.

### Autovacuum tuning

`setup_database.sql` applies custom autovacuum thresholds for the `messages` table.
The default PostgreSQL thresholds (20% of rows) are too high for a 100M+ row table and
would cause the planner statistics to go stale. The tuned values trigger `ANALYZE` after
every ~1% of new rows (approximately every 1–2 million messages).

To re-apply or inspect these settings:
```bash
psql -U extract_user -d extract_messages -f backend/configure-auto-analyze.sql
```

---

## Troubleshooting

### Search returns no results or is slow

1. Verify the trigram indexes exist and are valid:
   ```bash
   psql -U extract_user -d extract_messages -f backend/verify-search-uses-index.sql
   ```
2. If status is `INVALID`, drop and recreate from `setup_database.sql`.
3. If status is `VALID` but `Seq Scan` appears in `EXPLAIN`, run `ANALYZE messages;`.

### `EXPLAIN` shows `Seq Scan` instead of index scan

```sql
ANALYZE messages;
```

If that does not help, verify `pg_trgm` is installed:
```sql
SELECT extname, extversion FROM pg_extension WHERE extname = 'pg_trgm';
```

If missing, run as superuser:
```sql
CREATE EXTENSION pg_trgm;
```

### Port already in use

```bash
lsof -ti:3000 | xargs kill -9
npm start
```
