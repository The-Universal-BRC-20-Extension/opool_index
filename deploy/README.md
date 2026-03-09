# Industrial Deployment - Extract Messages Minimal

This guide describes how to deploy and maintain the OP_RETURN message extraction daemon in a production environment.

## Table of Contents

1. [Architecture](#architecture)
2. [Installation](#installation)
3. [Configuration](#configuration)
4. [Service Management](#service-management)
5. [Monitoring](#monitoring)
6. [Maintenance](#maintenance)
7. [Troubleshooting](#troubleshooting)

## Architecture

### Components

1. **ExtractionDaemon** (`src/services/daemon_service.py`)
   - Main service that runs continuously
   - Monitors the blockchain for new blocks
   - Extracts OP_RETURN messages
   - Automatic error handling and recovery

2. **StatusFileWriter** (`src/services/status_file.py`)
   - Writes status to a JSON file
   - Production-safe (no HTTP server)
   - Monitoring via file `/tmp/extract-messages-status.json`

3. **Systemd Service** (`deploy/systemd/extract-messages.service`)
   - Process management via systemd
   - Auto-restart on error
   - Resource limits

### Data Flow

```
Bitcoin Core (RPC) -> ExtractionDaemon -> PostgreSQL
                          |
                    StatusFileWriter -> /tmp/extract-messages-status.json
```

## Installation

### Prerequisites

- **Linux** with **systemd** (Ubuntu 20.04+, Debian 11+, CentOS 8+)
- **Python 3.11+** with pip3
- **PostgreSQL 13+** installed and running
- **Bitcoin Core** with RPC enabled
- **Root access** for systemd installation
- **Project deployed** in `/opt/opool_index`

> See [REQUIREMENTS.md](REQUIREMENTS.md) for the complete prerequisites list and installation checklist.

### Installation Steps

1. **Deploy the code**

```bash
# Clone or copy the project
sudo mkdir -p /opt/opool_index
sudo cp -r /path/to/opool_index/* /opt/opool_index/

# Install
cd /opt/opool_index
sudo bash deploy/scripts/install.sh
```

2. **Configure the environment**

```bash
# Create the .env file
sudo -u bitcoin nano /opt/opool_index/.env
```

Example `.env`:
```bash
# Database
DB_USER=extract_user
DB_PASSWORD=secure_password
DB_HOST=localhost
DB_PORT=5432
DB_NAME=extract_messages

# Bitcoin RPC (Option A: Cookie - Recommended)
BITCOIN_RPC_URL=http://localhost:8332
BITCOIN_RPC_COOKIE_FILE=/var/lib/bitcoin/.bitcoin/.cookie

# Bitcoin RPC (Option B: User/Password - Alternative)
# BITCOIN_RPC_URL=http://localhost:8332
# BITCOIN_RPC_USER=bitcoinrpc
# BITCOIN_RPC_PASSWORD=rpc_password

# Logging
LOG_LEVEL=INFO
```

3. **Initialize the database**

   **Option A — Empty schema** (then run extraction from block 0):

   ```bash
   # Create the database and tables
   psql -U postgres -f setup_database.sql
   ```

   **Option B — Restore from full snapshot** (pre-indexed DB, no extraction needed):

   1. Download release [v1.0_939788](https://github.com/YOUR_ORG/opool_index_public/releases/tag/v1.0_939788) and extract all `extract_messages_full.dump.part_*` files into a directory (e.g. `~/db_restore`).
   2. Reassemble and restore:

   ```bash
   cd ~/db_restore
   cat extract_messages_full.dump.part_* > extract_messages_full.dump

   createdb -U postgres extract_messages
   pg_restore -U your_user -d extract_messages \
     -j 4 --no-acl --no-owner \
     extract_messages_full.dump
   ```

   Replace `your_user` with the PostgreSQL user set in `.env` (`DB_USER`). Ensure the user exists and has rights on `extract_messages` (e.g. is owner or has been granted).

4. **Start the service**

```bash
sudo systemctl start extract-messages
sudo systemctl enable extract-messages  # Auto-start on boot
```

## Configuration

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `DB_USER` | PostgreSQL user | `user` |
| `DB_PASSWORD` | PostgreSQL password | `password` |
| `DB_HOST` | PostgreSQL host | `localhost` |
| `DB_PORT` | PostgreSQL port | `5432` |
| `DB_NAME` | Database name | `extract_messages` |
| `BITCOIN_RPC_URL` | Bitcoin RPC URL | `http://localhost:8332` |
| `BITCOIN_RPC_COOKIE_FILE` | RPC cookie path (recommended) | `/var/lib/bitcoin/.bitcoin/.cookie` |
| `BITCOIN_RPC_USER` | RPC user (if no cookie) | `bitcoinrpc` |
| `BITCOIN_RPC_PASSWORD` | RPC password (if no cookie) | `password` |
| `BITCOIN_RPC_TIMEOUT` | RPC request timeout in seconds | (see bitcoin_rpc.py) |
| `BITCOIN_RPC_RECONNECT_AFTER_CALLS` | Force reconnection after N RPC calls | (see bitcoin_rpc.py) |
| `BITCOIN_RPC_RECONNECT_AFTER_SECONDS` | Force reconnection after N seconds | (see bitcoin_rpc.py) |
| `LOG_LEVEL` | Log level | `INFO` |

### RPC Connection Configuration

The service handles common RPC errors ("Request-sent", timeout, broken pipe) with automatic retry and exponential backoff. For persistent RPC issues:

- Check that Bitcoin Core is running
- Verify cookie file permissions (600, readable by service user)
- Check timeout settings in `.env` (BITCOIN_RPC_TIMEOUT)

RPC connection behavior is configurable:

- **BITCOIN_RPC_TIMEOUT**: Configurable timeout for RPC requests
- **BITCOIN_RPC_RECONNECT_AFTER_CALLS**: Periodic reconnection after N RPC calls
- **BITCOIN_RPC_RECONNECT_AFTER_SECONDS**: Periodic reconnection after N seconds
- Thread-safe connection management in `bitcoin_rpc.py`

### Service Parameters

Modify `/etc/systemd/system/extract-messages.service`:

```ini
# Poll interval (seconds between checks)
--poll-interval 60

# DB insertion batch size
--batch-size 1000

# Checkpoint interval (blocks)
--checkpoint-interval 100

# Parallel workers (1 = sequential, DEFAULT: 1)
# WARNING: Parallel processing is NOT fully tested. Use with caution (max_workers > 1).
# Do not use in production without prior testing.
--max-workers 1
```

After modification:
```bash
sudo systemctl daemon-reload
sudo systemctl restart extract-messages
```

## Service Management

### Basic Commands

```bash
# Start
sudo systemctl start extract-messages

# Stop
sudo systemctl stop extract-messages

# Restart
sudo systemctl restart extract-messages

# Status
sudo systemctl status extract-messages

# Enable on boot
sudo systemctl enable extract-messages

# Disable on boot
sudo systemctl disable extract-messages
```

### Logs

The daemon writes logs to two locations:
1. **File**: `/var/log/extract-messages/extract-messages.log` (with automatic rotation)
2. **Systemd journal**: `journalctl -u extract-messages`

#### Viewing Script (Recommended)

```bash
# View recent logs (from file and journal)
./deploy/scripts/view_logs.sh

# Follow logs in real time
./deploy/scripts/view_logs.sh -f

# View last 500 lines
./deploy/scripts/view_logs.sh -n 500

# View errors only
./deploy/scripts/view_logs.sh -e

# View from file only
./deploy/scripts/view_logs.sh -s file

# Follow errors in real time
./deploy/scripts/view_logs.sh -f -e
```

#### Direct Commands

```bash
# Logs from file
tail -f /var/log/extract-messages/extract-messages.log

# Logs from systemd journal
sudo journalctl -u extract-messages -f

# Last 100 lines from file
tail -n 100 /var/log/extract-messages/extract-messages.log

# Logs from today (journal)
sudo journalctl -u extract-messages --since today

# Search for errors
grep -i error /var/log/extract-messages/extract-messages.log

# Log rotation (view old files)
ls -lh /var/log/extract-messages/
```

#### Log Rotation

Logs are automatically rotated daily via logrotate:
- Files retained: 7 days
- Compression: after rotation
- Configuration: `/etc/logrotate.d/extract-messages`

## Monitoring

### Health Checks

#### Status File (Production-Safe)

The daemon writes its status to a JSON file instead of exposing an HTTP server.
This is safer for production environments with many services.

```bash
# Read status from file
cat /tmp/extract-messages-status.json | jq

# Use the verification script
./deploy/scripts/check_status.sh

# Check health
jq -r '.health.healthy' /tmp/extract-messages-status.json

# Check lag
jq -r '.health.lag_blocks' /tmp/extract-messages-status.json
```

### Metrics (via Status File)

The status file contains all necessary metrics. For Prometheus, use a custom exporter that reads this file.

Metrics available in the status file:

- `status.statistics.blocks_processed` - Blocks processed
- `status.statistics.messages_extracted` - Messages extracted
- `status.statistics.errors` - Error count
- `status.statistics.uptime_seconds` - Uptime
- `health.healthy` - Health status (true/false)
- `health.lag_blocks` - Lag in blocks
- `health.rpc_connected` - RPC connection (true/false)
- `health.db_connected` - DB connection (true/false)
- `current_block_height` - Current blockchain height
- `last_processed_height` - Last processed block

### Monitoring Integration

#### Prometheus (via File Exporter)

Create a custom exporter that reads `/tmp/extract-messages-status.json` and exposes metrics in Prometheus format.

Alternative: Use Node Exporter's `textfile` collector:

```bash
# Copy status file to textfile directory
cp /tmp/extract-messages-status.json /var/lib/node_exporter/textfile_collector/extract-messages.prom
```

#### Monitoring via Status File

```bash
# Simple monitoring script
watch -n 5 'cat /tmp/extract-messages-status.json | jq ".health, .status.statistics"'
```

#### Grafana Dashboard

Create a dashboard with Prometheus metrics to visualize:
- Processing rate (blocks/hour)
- Messages extracted per hour
- Processing lag
- Errors and health status
- Resource usage

#### Alerting (Alertmanager)

Example alerts:

```yaml
groups:
  - name: extract_messages
    rules:
      - alert: ExtractionDaemonDown
        expr: extraction_daemon_healthy == 0
        for: 5m
        annotations:
          summary: "Extraction daemon is unhealthy"

      - alert: HighProcessingLag
        expr: extraction_daemon_lag_blocks > 10
        for: 10m
        annotations:
          summary: "Processing lag is high"

      - alert: HighErrorRate
        expr: rate(extraction_daemon_errors_total[5m]) > 0.1
        for: 5m
        annotations:
          summary: "High error rate detected"
```

## Maintenance

### Updates

```bash
# Stop the service
sudo systemctl stop extract-messages

# Update the code
cd /opt/opool_index
sudo -u bitcoin git pull  # or copy new files

# Update dependencies
cd /opt/opool_index
sudo -u bitcoin pipenv install

# Restart
sudo systemctl start extract-messages
```

### Consistency Verification

```bash
# Verify last processed block
psql -U extract_user -d extract_messages -c "
SELECT MAX(height) as last_processed
FROM processed_blocks;
"

# Verify last op_return_number
psql -U extract_user -d extract_messages -c "
SELECT MAX(op_return_number) as last_op_return
FROM messages;
"

# Compare with blockchain
bitcoin-cli getblockcount
```

### Backup

```bash
# Database backup
pg_dump -U extract_user extract_messages > backup_$(date +%Y%m%d_%H%M%S).sql

# Checkpoint backup
cp /opt/opool_index/extract_messages_checkpoint.txt \
   backup_checkpoint_$(date +%Y%m%d_%H%M%S).txt
```

## Troubleshooting

### Service fails to start

```bash
# Check logs
sudo journalctl -u extract-messages -n 50

# Check configuration
sudo systemctl cat extract-messages

# Test manually
cd /opt/opool_index
sudo -u bitcoin pipenv run python scripts/extract_daemon.py --poll-interval 60
```

### RPC connection errors

The service handles "Request-sent", timeout, and broken pipe errors with automatic retry and exponential backoff. If RPC issues persist:

```bash
# Verify Bitcoin Core is running
bitcoin-cli getblockcount

# Verify credentials in .env
sudo -u bitcoin cat /opt/opool_index/.env | grep BITCOIN_RPC

# Verify cookie file permissions (if using cookie auth)
ls -l /var/lib/bitcoin/.bitcoin/.cookie

# Check timeout settings in .env
# BITCOIN_RPC_TIMEOUT, BITCOIN_RPC_RECONNECT_AFTER_CALLS, BITCOIN_RPC_RECONNECT_AFTER_SECONDS

# Test connection
curl --user bitcoinrpc:password \
     --data-binary '{"jsonrpc": "1.0", "id":"test", "method": "getblockcount", "params": []}' \
     -H 'content-type: text/plain;' http://localhost:8332/
```

### DB connection errors

```bash
# Verify PostgreSQL is running
sudo systemctl status postgresql

# Test connection
psql -U extract_user -d extract_messages -c "SELECT 1;"

# Verify credentials in .env
sudo -u bitcoin cat /opt/opool_index/.env | grep DB_
```

### Daemon stops frequently

```bash
# Check resource limits
sudo systemctl status extract-messages

# Increase limits in the service
# MemoryMax=8G
# CPUQuota=300%

# Restart
sudo systemctl daemon-reload
sudo systemctl restart extract-messages
```

### High processing lag

```bash
# Check lag
jq -r '.health.lag_blocks' /tmp/extract-messages-status.json

# Increase parallel workers (use with caution - not fully tested)
# --max-workers 4

# Reduce poll interval
# --poll-interval 30
```

## Operational Notes

### Performance

- **Poll Interval**: 60 seconds is a good compromise
- **Batch Size**: 1000-5000 depending on DB load
- **Workers**: 1 (sequential) by default - parallel processing is NOT fully tested, use with caution
- **Checkpoint Interval**: 100 blocks to balance performance and recovery

### Security

- The service runs under a dedicated user (`bitcoin`)
- No root privileges
- System file protection
- Secrets in `.env` (permissions 600)

### Scalability

For very high volumes:
- Optimize PostgreSQL (indexes, vacuum, analyze)
- Use connection pooling
- Increase `batch_size` to reduce DB calls
- WARNING: Parallel mode (`max_workers > 1`) is not fully tested - use with caution

## Resources

- Bitcoin RPC Documentation: https://bitcoin.org/en/developer-reference#rpc-quick-reference
- PostgreSQL Performance: https://www.postgresql.org/docs/current/performance-tips.html
- Systemd Service: https://www.freedesktop.org/software/systemd/man/systemd.service.html
