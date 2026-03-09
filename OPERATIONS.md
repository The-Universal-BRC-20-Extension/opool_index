# Operations Guide - Extract Messages

## Overview

This document describes the daily operations for maintaining the OP_RETURN message extraction daemon in production.

## Daily Checklist

### Morning (9:00)

- [ ] Check service status: `systemctl status extract-messages`
- [ ] Check recent logs: `journalctl -u extract-messages --since "1 hour ago"`
- [ ] Check health status: `./deploy/scripts/check_status.sh` or `jq -r '.health.healthy' /tmp/extract-messages-status.json`
- [ ] Check processing lag: `jq -r '.health.lag_blocks' /tmp/extract-messages-status.json`

### Evening (18:00)

- [ ] Review daily metrics
- [ ] Check for errors: `journalctl -u extract-messages | grep ERROR | tail -20`
- [ ] Check disk space: `df -h`

## Useful Commands

### Status and Monitoring

```bash
# Service status
sudo systemctl status extract-messages

# Health check via status file (production-safe)
./deploy/scripts/check_status.sh

# Full status from file
cat /tmp/extract-messages-status.json | jq

# Quick health check
jq -r '.health.healthy' /tmp/extract-messages-status.json

# Full status
jq '.status' /tmp/extract-messages-status.json

# Processing lag
jq -r '.health.lag_blocks' /tmp/extract-messages-status.json

# Statistics
jq '.status.statistics' /tmp/extract-messages-status.json
```

### Logs

#### Visualization Script (Easy)

```bash
# View latest logs
./deploy/scripts/view_logs.sh

# Follow in real time
./deploy/scripts/view_logs.sh -f

# View errors only
./deploy/scripts/view_logs.sh -e

# Follow errors in real time
./deploy/scripts/view_logs.sh -f -e

# View last 500 lines
./deploy/scripts/view_logs.sh -n 500
```

#### Logs from File

```bash
# Follow in real time
tail -f /var/log/extract-messages/extract-messages.log

# Last 100 lines
tail -n 100 /var/log/extract-messages/extract-messages.log

# Search for errors
grep -i error /var/log/extract-messages/extract-messages.log

# View rotated log files
ls -lh /var/log/extract-messages/
```

#### Logs from Systemd Journal

```bash
# Real-time logs
sudo journalctl -u extract-messages -f

# Last 100 lines
sudo journalctl -u extract-messages -n 100

# Logs since today
sudo journalctl -u extract-messages --since today

# Errors only
sudo journalctl -u extract-messages | grep -i error

# Logs for a specific period
sudo journalctl -u extract-messages --since "2024-01-01 00:00:00" --until "2024-01-01 23:59:59"
```

### Database

```bash
# Last processed block
psql -U extract_user -d extract_messages -c "
SELECT MAX(height) as last_processed, 
       MAX(timestamp) as last_timestamp
FROM processed_blocks;
"

# Last op_return_number
psql -U extract_user -d extract_messages -c "
SELECT MAX(op_return_number) as last_op_return
FROM messages;
"

# Today's statistics
psql -U extract_user -d extract_messages -c "
SELECT 
    DATE(timestamp) as date,
    COUNT(*) as messages,
    COUNT(DISTINCT block_height) as blocks
FROM messages
WHERE timestamp >= CURRENT_DATE
GROUP BY DATE(timestamp);
"

# Messages by protocol
psql -U extract_user -d extract_messages -c "
SELECT 
    protocol,
    COUNT(*) as count
FROM messages
WHERE protocol IS NOT NULL
GROUP BY protocol
ORDER BY count DESC;
"
```

## Emergency Procedures

### Service Stops

```bash
# 1. Check logs
sudo journalctl -u extract-messages -n 50

# 2. Restart
sudo systemctl restart extract-messages

# 3. Verify it starts
sudo systemctl status extract-messages

# 4. If problem persists, test manually
cd /opt/opool_index
sudo -u bitcoin pipenv run python scripts/extract_daemon.py --poll-interval 60
```

### High Lag (> 10 blocks)

```bash
# 1. Check current lag
jq -r '.health.lag_blocks' /tmp/extract-messages-status.json

# 2. Check recent errors
sudo journalctl -u extract-messages --since "10 minutes ago" | grep ERROR

# 3. If no errors, increase workers (WARNING: UNTESTED - use with caution)
# Edit /etc/systemd/system/extract-messages.service
# Change --max-workers 1 to --max-workers 2 (or more, but test first)

# 4. Restart
sudo systemctl daemon-reload
sudo systemctl restart extract-messages
```

### Frequent RPC Errors

```bash
# 1. Verify Bitcoin Core is running
bitcoin-cli getblockcount

# 2. Check RPC logs
bitcoin-cli getnetworkinfo

# 3. Verify credentials
sudo -u bitcoin cat /opt/opool_index/.env | grep BITCOIN_RPC

# 4. Test connection
curl --user bitcoinrpc:password \
     --data-binary '{"jsonrpc": "1.0", "id":"test", "method": "getblockcount", "params": []}' \
     -H 'content-type: text/plain;' http://localhost:8332/
```

### Frequent DB Errors

```bash
# 1. Verify PostgreSQL is running
sudo systemctl status postgresql

# 2. Check connections
psql -U extract_user -d extract_messages -c "
SELECT count(*) as connections 
FROM pg_stat_activity 
WHERE datname = 'extract_messages';
"

# 3. Check disk space
df -h /var/lib/postgresql

# 4. Check locks
psql -U extract_user -d extract_messages -c "
SELECT * FROM pg_locks WHERE NOT granted;
"
```

## Regular Maintenance

### Weekly

```bash
# Vacuum and analyze database
psql -U extract_user -d extract_messages -c "VACUUM ANALYZE messages;"
psql -U extract_user -d extract_messages -c "VACUUM ANALYZE processed_blocks;"

# Check database size
psql -U extract_user -d extract_messages -c "
SELECT 
    pg_size_pretty(pg_database_size('extract_messages')) as database_size,
    pg_size_pretty(pg_total_relation_size('messages')) as messages_size,
    pg_size_pretty(pg_total_relation_size('processed_blocks')) as blocks_size;
"
```

### Monthly

```bash
# Full backup
pg_dump -U extract_user extract_messages | gzip > backup_$(date +%Y%m%d).sql.gz

# Verify data integrity
psql -U extract_user -d extract_messages -c "
SELECT 
    COUNT(*) as total_messages,
    COUNT(DISTINCT block_height) as unique_blocks,
    MIN(op_return_number) as min_op_return,
    MAX(op_return_number) as max_op_return
FROM messages;
"

# Check for gaps in op_return_number
psql -U extract_user -d extract_messages -c "
SELECT 
    op_return_number - LAG(op_return_number) OVER (ORDER BY op_return_number) as gap
FROM messages
ORDER BY op_return_number
LIMIT 1000;
"
```

## Key Metrics

### KPIs to Monitor

1. **Processing Lag**: Should be < 5 blocks under normal conditions
2. **Error Rate**: Should be < 0.1% of processed blocks
3. **Uptime**: Should be > 99.9%
4. **Processing Rate**: Blocks per hour according to configuration

### Alerts to Configure

- Lag > 10 blocks for > 10 minutes
- Service down for > 5 minutes
- Error rate > 1% over 5 minutes
- Disk space < 20%

## Security

### Password Rotation

```bash
# 1. Change DB password
psql -U postgres -c "ALTER USER extract_user WITH PASSWORD 'new_password';"

# 2. Update .env
sudo -u bitcoin nano /opt/opool_index/.env

# 3. Restart service
sudo systemctl restart extract-messages
```

### Log Auditing

```bash
# Check for unauthorized access
sudo journalctl -u extract-messages | grep -i "unauthorized\|forbidden\|401\|403"

# Check connection attempts
sudo journalctl -u extract-messages | grep -i "connection\|connect"
```

## Contacts and Escalation

- **Level 1**: Check logs and restart
- **Level 2**: Check configuration and dependencies
- **Level 3**: Contact development team

## Change Log

Document all changes:
- Code updates
- Configuration changes
- Incidents and resolutions
- Performance modifications
