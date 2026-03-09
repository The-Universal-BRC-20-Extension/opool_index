# Bitcoin OP_RETURN Indexer

A production-ready Bitcoin OP_RETURN message extractor that scans the blockchain, decodes OP_RETURN outputs, and stores them in PostgreSQL with full metadata.

## Features

- **Full blockchain scanning** from any block height to current tip
- **Protocol detection**: Runestone, BRC-20, Omni, Ordinals, Counterparty, Stamps, and more
- **Text decoding** with multi-encoding support (UTF-8, ASCII, Latin-1)
- **Address extraction**: creator address (vin[0]) and owner address (vout after OP_RETURN)
- **Sequential OP_RETURN numbering** for resumable indexing and consistency checks
- **Daemon mode** with continuous polling, health checks, and graceful shutdown
- **Parallel processing** support with atomic counter for OP_RETURN number assignment
- **Robust RPC handling** with automatic retry, exponential backoff, and reconnection
- **Production deployment** with systemd, logrotate, and status file monitoring

## Prerequisites

- Python 3.11+
- PostgreSQL 13+
- Bitcoin Core (fully synced, with RPC enabled and `txindex=1`)
- SQL-compatible database (PostgreSQL 13+ recommended)

> [!IMPORTANT]
> **Requirement**: Bitcoin Core must be started with `txindex=1` in `bitcoin.conf` to allow the extraction of creator addresses (vin[0] resolution).

See [deploy/REQUIREMENTS.md](deploy/REQUIREMENTS.md) for detailed requirements.

## Quick Start

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env with your database and Bitcoin RPC credentials
```

### 3. Create database tables

```bash
psql -U your_user -d your_database -f setup_database.sql
```

### 4. Run extraction

```bash
# Extract from block 0 to current height (resumes automatically)
python scripts/extract_messages.py

# Extract a specific range
python scripts/extract_messages.py --start-height 800000 --end-height 850000

# Run as continuous daemon
python scripts/extract_daemon.py --poll-interval 60
```

## Usage

### One-time Extraction

```bash
python scripts/extract_messages.py [OPTIONS]
```

| Option | Default | Description |
|--------|---------|-------------|
| `--start-height` | Auto-resume | Starting block height |
| `--end-height` | Current tip | Ending block height |
| `--batch-size` | 1000 | Messages per database insert batch |
| `--checkpoint-interval` | 100 | Blocks between checkpoint saves |
| `--no-resume` | False | Start fresh (ignore checkpoint/DB state) |
| `--skip-creator-address` | False | Skip creator address extraction (faster) |
| `--parallel` | False | Enable parallel block processing |
| `--max-workers` | 2 | Parallel workers (use with `--parallel`) |

### Daemon Mode

```bash
python scripts/extract_daemon.py [OPTIONS]
```

| Option | Default | Description |
|--------|---------|-------------|
| `--poll-interval` | 60 | Seconds between blockchain checks |
| `--batch-size` | 1000 | Messages per database insert batch |
| `--checkpoint-interval` | 100 | Blocks between checkpoints |
| `--max-workers` | 1 | Parallel workers (1 = sequential) |
| `--skip-creator-address` | False | Skip creator address extraction |
| `--status-file` | `/tmp/extract-messages-status.json` | Status file path |
| `--no-status-file` | False | Disable status file |
| `--log-file` | Auto | Log file path |
| `--no-log-file` | False | Disable file logging |

### Database Integrity Check

```bash
python scripts/diagnose_db_integrity.py
```

Checks for gaps in `op_return_number`, missing blocks, duplicates, and sequence inconsistencies.

## Configuration

All configuration is via environment variables (`.env` file). See [`.env.example`](.env.example) for all options.

### Key Settings

| Variable | Default | Description |
|----------|---------|-------------|
| `DB_USER` | `user` | PostgreSQL username |
| `DB_PASSWORD` | `password` | PostgreSQL password |
| `DB_HOST` | `localhost` | PostgreSQL host |
| `DB_PORT` | `5432` | PostgreSQL port |
| `DB_NAME` | `extract_messages` | Database name |
| `BITCOIN_RPC_URL` | `http://localhost:8332` | Bitcoin Core RPC URL |
| `BITCOIN_RPC_COOKIE_FILE` | `/var/lib/bitcoin/.bitcoin/.cookie` | Cookie auth file |
| `BITCOIN_RPC_TIMEOUT` | `60` | RPC timeout (seconds) |
| `START_BLOCK_HEIGHT` | `0` | Default starting block |
| `BATCH_SIZE` | `1000` | Default batch size |

## Architecture

```
src/
  config.py                    # Pydantic Settings configuration
  database/
    connection.py              # SQLAlchemy engine and session
  models/
    base.py                    # Declarative base
    message.py                 # OP_RETURN message model
    processed_block.py         # Processed block tracking model
    bitcoin_rpc.py             # Bitcoin RPC client with retry logic
  services/
    message_extractor.py       # Core OP_RETURN extraction and decoding
    daemon_service.py          # Continuous extraction daemon
    utxo_service.py            # UTXO input address resolution
    health_server.py           # HTTP health/metrics endpoint
    status_file.py             # JSON status file writer
  utils/
    bitcoin.py                 # Bitcoin script parsing and address extraction
    json_serializer.py         # JSON encoder with datetime support
    logging_config.py          # Structured logging setup
scripts/
  extract_messages.py          # One-time extraction entry point
  extract_daemon.py            # Daemon entry point
  diagnose_db_integrity.py     # Database integrity checker
deploy/
  systemd/                     # Systemd service unit
  scripts/                     # Deployment and monitoring scripts
```

## Optional: Backend API

A Node.js REST API in `backend/` serves the indexed data (search, pagination, preview). See [docs/BACKEND.md](docs/BACKEND.md) and [backend/README.md](backend/README.md) for setup.

## Database Schema

Two tables are created by `setup_database.sql`:

- **`messages`**: Stores each OP_RETURN output with `op_return_number`, `txid`, `block_height`, `raw_data_hex`, `decoded_text`, `protocol`, `creator_address`, `owner_address`, and more.
- **`processed_blocks`**: Tracks which blocks have been processed, with OP_RETURN counts.

## Deployment

For production deployment with systemd, see [deploy/README.md](deploy/README.md).

```bash
# Quick deploy
sudo bash deploy.sh
```

## Troubleshooting

See [deploy/TROUBLESHOOTING.md](deploy/TROUBLESHOOTING.md) for common issues and solutions.

## Security

See [docs/SECURITY.md](docs/SECURITY.md) for the security audit and known limitations.

## Disclaimer

This software is an **indexer of OP_RETURN messages**. It extracts and decodes data but does **not validate protocol consensus rules** (e.g., it does not verify BRC-20 balances or Runestone validity). Use it as a discovery and analytics tool. The authors are not responsible for any financial decisions made based on this indexed data.

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.

