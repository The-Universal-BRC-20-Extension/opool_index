#!/bin/bash
#
# Check daemon status from status file
#
# This script reads the status file instead of using HTTP endpoint
# Safer for production environments
#

STATUS_FILE="${STATUS_FILE:-/tmp/extract-messages-status.json}"

if [ ! -f "$STATUS_FILE" ]; then
    echo "CRITICAL: Status file not found: $STATUS_FILE"
    exit 2
fi

# Check if file is recent (updated in last 2 minutes)
if [ -f "$STATUS_FILE" ]; then
    file_age=$(($(date +%s) - $(stat -c %Y "$STATUS_FILE")))
    if [ $file_age -gt 120 ]; then
        echo "WARNING: Status file is stale (${file_age}s old)"
        exit 1
    fi
fi

# Parse JSON (requires jq)
if ! command -v jq &> /dev/null; then
    echo "ERROR: jq is required for status parsing"
    exit 3
fi

# Check health
healthy=$(jq -r '.health.healthy // false' "$STATUS_FILE")
running=$(jq -r '.status.running // false' "$STATUS_FILE")
lag_blocks=$(jq -r '.health.lag_blocks // 999' "$STATUS_FILE")

if [ "$healthy" = "true" ] && [ "$running" = "true" ]; then
    if [ "$lag_blocks" -lt 10 ]; then
        echo "OK: Daemon is healthy (lag: ${lag_blocks} blocks)"
        exit 0
    else
        echo "WARNING: Daemon is running but lagging (${lag_blocks} blocks)"
        exit 1
    fi
else
    echo "CRITICAL: Daemon is unhealthy or not running"
    jq '.health' "$STATUS_FILE"
    exit 2
fi

