# Security Audit

Last reviewed: 2026-03

## Overview

This document summarizes the security posture of the Bitcoin OP_RETURN Indexer. The project extracts and stores OP_RETURN data from Bitcoin transactions -- it does not handle funds, private keys, or wallet operations.

## Authentication

### Bitcoin RPC

Two authentication methods are supported:

1. **Cookie-based** (recommended): Reads credentials from Bitcoin Core's `.cookie` file. Requires file system access permissions.
2. **User/password**: Credentials via `BITCOIN_RPC_USER` and `BITCOIN_RPC_PASSWORD` environment variables.

Cookie authentication takes precedence when a valid cookie file exists.

### Database

PostgreSQL credentials are configured via environment variables (`DB_USER`, `DB_PASSWORD`, etc.). The connection string is assembled by Pydantic Settings and never logged.

## SQL Injection Prevention

All database operations use **SQLAlchemy ORM** exclusively. The only raw SQL is:
- `SELECT 1` for health checks (constant, no user input)
- `setup_database.sql` for initial table creation (run manually by operator)
- `diagnose_db_integrity.py` uses `text()` with hardcoded queries (no user input)

No user-supplied input is ever interpolated into SQL strings.

## Secrets Management

- All secrets are loaded from environment variables via Pydantic Settings (`.env` file)
- `.env` is excluded from version control via `.gitignore`
- No secrets are hardcoded in source code
- Placeholder default values (`user`, `password`) are used in config for development only
- The RPC service rejects the placeholder password `"your_rpc_password_here"` at startup

## Error Handling

- Internal error details are logged to structured log files but never exposed via external interfaces
- The health check HTTP endpoint (`health_server.py`) exposes only status information (healthy/unhealthy, lag count), not internal errors
- Database errors trigger rollback and are logged without exposing query details

## Known Limitations

### Simplified Bech32 Address Encoding

The `bitcoin.py` utility uses simplified Bech32/Bech32m address generation for P2WPKH, P2WSH, and P2TR outputs. These addresses are stored as `bc1{hex}` / `tb1{hex}` rather than proper Bech32/Bech32m encoding. This is sufficient for identification purposes but the stored addresses may not match standard Bitcoin address formats exactly.

**Impact**: Low. Addresses are used for reference/lookup only, not for sending transactions.

### Health Check Endpoint Without Authentication

The HTTP health server (`health_server.py`) binds to `127.0.0.1` by default and does not require authentication. It exposes:
- Service health status
- Processing lag (blocks behind)
- Prometheus-format metrics

**Mitigation**: Bind to localhost only (default). Do not expose to public networks without a reverse proxy with authentication.

### Parallel Processing

Parallel block processing (`--parallel` / `--max-workers > 1`) is functional but **not fully validated** for production use. Sequential processing (default) is recommended.

## Dependency Audit

| Package | Version | Purpose | Risk |
|---------|---------|---------|------|
| sqlalchemy | 2.0.41 | ORM / database | Low - mature, well-audited |
| psycopg2-binary | 2.9.10 | PostgreSQL driver | Low - standard driver |
| python-bitcoinrpc | 1.0 | Bitcoin RPC client | Low - thin HTTP wrapper |
| pydantic | 2.11.7 | Data validation | Low - widely used |
| pydantic-settings | 2.10.1 | Environment config | Low - Pydantic extension |
| structlog | 25.4.0 | Structured logging | Low - logging only |
| base58 | 2.1.1 | Base58 encoding | Low - pure Python, small |
| python-dotenv | 1.1.1 | .env file loading | Low - file reading only |

Optional (not required):
- `python-magic`: MIME type detection from binary data
- `filetype`: Alternative MIME detection

No known critical vulnerabilities in the dependency chain at time of review.

## Recommendations

1. **Rotate credentials** after initial setup if defaults were used
2. **Restrict database access** to the application user with minimal privileges (SELECT, INSERT, UPDATE on `messages` and `processed_blocks` tables)
3. **Use cookie authentication** for Bitcoin RPC when possible
4. **Monitor logs** for authentication failures and connection errors
5. **Keep dependencies updated** with `pip install --upgrade -r requirements.txt`
