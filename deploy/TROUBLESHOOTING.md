# Troubleshooting Guide - Extract Messages Minimal

## Problem Diagnosis

### Known Issue: JSON Serialization (Resolved in current version)

**Symptom:**
```
Object of type datetime is not JSON serializable
status_file: "/tmp/extract-messages-status.json"
event: "Failed to write status file"
```

**Cause:**
The status file contains `datetime` objects that cannot be serialized directly to JSON. The datetime objects are in:
- `stats["start_time"]`
- `stats["last_success_time"]`
- `health_status["last_check"]`

**Impact:**
- The status file is not written
- Block processing continues normally
- The database is NOT affected

**Solution:**
Fix applied in:
- `src/utils/json_serializer.py` - New module with custom JSONEncoder
- `src/services/status_file.py` - Now uses `json_dump` with datetime support
- `src/services/daemon_service.py` - Converts datetime to ISO format in `get_status()`

**Verification:**
```bash
# Verify the status file is now written
cat /tmp/extract-messages-status.json | jq

# Verify logs (should no longer show error)
sudo journalctl -u extract-messages | grep "Failed to write status file"
```

### Problem 2: RPC Connection Errors

**Common RPC Errors:**

- **"Request-sent"**: Stale HTTP connection; the server closed the connection before the response was received.
- **"Broken pipe"**: The server closed the connection unexpectedly.
- **Timeout errors**: RPC request exceeded the configured timeout.

**Symptom:**
```
RPC connection error detected, forcing reconnection
error: "Request-sent"
attempt: 2, max_retries: 3
```

**Cause:**
Temporary connection error with Bitcoin RPC. The service handles these automatically.

**Impact:**
- Temporary delay in processing (a few seconds)
- Automatic reconnection succeeds
- Processing resumes normally after reconnection
- The database is NOT corrupted (transactions are atomic)

**Solution:**
The `bitcoin_rpc.py` service handles these errors automatically with:
- `retry_on_rpc_error` decorator for automatic retries with exponential backoff
- Forced reconnection on connection errors
- Periodic reconnection to prevent stale connections

No manual action required for transient errors.

**Configuration Options:**

For persistent RPC issues, adjust these settings in `.env`:

| Variable | Description |
|----------|-------------|
| `BITCOIN_RPC_TIMEOUT` | RPC request timeout in seconds. Increase if you see timeout errors. |
| `BITCOIN_RPC_RECONNECT_AFTER_CALLS` | Force reconnection after N RPC calls to prevent stale connections. |
| `BITCOIN_RPC_RECONNECT_AFTER_SECONDS` | Force reconnection after N seconds of activity. |

**Verification:**
```bash
# Verify processing continues
sudo journalctl -u extract-messages | grep "OP_RETURN extraction completed" | tail -5

# Verify successful reconnections
sudo journalctl -u extract-messages | grep "RPC connection established successfully"
```

## Database Integrity Diagnosis

### Diagnostic Script

A script is available to verify database integrity:

```bash
# Run the diagnostic
cd /opt/opool_index
sudo -u bitcoin pipenv run python scripts/diagnose_db_integrity.py
```

The script checks:
1. **Gaps in op_return_number** - Detects missing sequence numbers
2. **Block coverage** - Verifies all blocks in a range are processed
3. **Messages/blocks consistency** - Verifies all messages have a corresponding block
4. **Duplications** - Detects duplicate op_return_numbers or blocks
5. **Sequence integrity** - Verifies op_return_number sequence per block

### Manual Checks

```bash
# Check gaps in op_return_number
psql -U extract_user -d extract_messages -c "
SELECT
    op_return_number - LAG(op_return_number) OVER (ORDER BY op_return_number) as gap,
    op_return_number
FROM messages
WHERE op_return_number - LAG(op_return_number) OVER (ORDER BY op_return_number) > 1
ORDER BY op_return_number
LIMIT 20;
"

# Check missing blocks
psql -U extract_user -d extract_messages -c "
WITH block_range AS (
    SELECT
        MIN(height) as min_height,
        MAX(height) as max_height
    FROM processed_blocks
),
all_heights AS (
    SELECT generate_series(min_height, max_height) as height
    FROM block_range
)
SELECT a.height as missing_block
FROM all_heights a
LEFT JOIN processed_blocks pb ON a.height = pb.height
WHERE pb.height IS NULL
ORDER BY a.height
LIMIT 20;
"

# Check orphan messages (messages without corresponding block)
psql -U extract_user -d extract_messages -c "
SELECT DISTINCT m.block_height, COUNT(*) as message_count
FROM messages m
LEFT JOIN processed_blocks pb ON m.block_height = pb.height
WHERE pb.height IS NULL
GROUP BY m.block_height
ORDER BY m.block_height
LIMIT 20;
"
```

## Error Impact Summary

### JSON Serialization Issue
- **Impact on processing**: NONE - Processing continues normally
- **Impact on DB**: NONE - No DB writes affected
- **Impact on monitoring**: Status file not written (resolved in current version)

### RPC "Request-sent" and Related Errors
- **Impact on processing**: Temporary delay of a few seconds
- **Impact on DB**: NONE - Transactions are atomic, no corruption
- **Impact on data**: NONE - The retry system ensures consistency

### Protection Architecture

The system is designed to handle these errors:

1. **Atomic Transactions**: Each block is processed in a DB transaction. On error, the transaction is rolled back; no corruption.

2. **Retry System**: RPC errors trigger automatic retries with exponential backoff.

3. **Automatic Reconnection**: Connection errors trigger forced reconnection.

4. **Checkpointing**: Checkpoints allow resuming processing after interruption.

## Corrective Actions

### 1. JSON Serialization Issue

This issue is resolved in the current version. If you encounter it after an upgrade or code change, restart the service:

```bash
sudo systemctl restart extract-messages
sudo systemctl status extract-messages
```

### 2. Verify DB Integrity

```bash
# Run the diagnostic script
cd /opt/opool_index
sudo -u bitcoin pipenv run python scripts/diagnose_db_integrity.py
```

### 3. If Gaps Are Detected

If the diagnostic reveals gaps or missing blocks:

```bash
# Option 1: Resume processing from the last processed block
# The daemon will automatically resume from the last block in processed_blocks

# Option 2: Force reprocessing of a block range
# (requires a specialized script, to be created if necessary)
```

## Post-Correction Monitoring

After applying corrections, monitor:

```bash
# Verify the status file is written
watch -n 5 'cat /tmp/extract-messages-status.json | jq .timestamp'

# Verify logs (should no longer show serialization errors)
sudo journalctl -u extract-messages -f | grep -i "serializable\|status file"

# Verify processing continues
sudo journalctl -u extract-messages | grep "OP_RETURN extraction completed" | tail -10
```

## Alert Signals

If you see these errors after applying corrections, investigate further:

1. **Persistent serialization errors** - Verify corrections are deployed
2. **Significant gaps in op_return_number** - Possible concurrency issue (if max_workers > 1)
3. **Many missing blocks** - Possible checkpoint or DB transaction issue
4. **Duplications** - Critical issue requiring immediate investigation
