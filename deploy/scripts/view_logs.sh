#!/bin/bash
#
# View logs from extract-messages daemon
#
# Provides easy access to logs from both file and journalctl
#

LOG_FILE="${LOG_FILE:-/var/log/extract-messages/extract-messages.log}"
FOLLOW="${FOLLOW:-false}"
LINES="${LINES:-100}"
SOURCE="${SOURCE:-both}"  # file, journal, both

usage() {
    cat << EOF
Usage: $0 [OPTIONS]

View logs from extract-messages daemon.

OPTIONS:
    -f, --follow          Follow log output (like tail -f)
    -n, --lines N         Show last N lines (default: 100)
    -s, --source SOURCE   Log source: file, journal, both (default: both)
    -l, --log-file PATH   Custom log file path (default: $LOG_FILE)
    -e, --errors          Show only errors
    -w, --warnings        Show only warnings and errors
    -h, --help            Show this help message

EXAMPLES:
    $0                    # Show last 100 lines from both sources
    $0 -f                 # Follow logs in real-time
    $0 -n 500             # Show last 500 lines
    $0 -s file            # Show only file logs
    $0 -e                 # Show only errors
    $0 -f -e              # Follow errors in real-time
EOF
}

# Parse arguments
while [[ $# -gt 0 ]]; do
    case $1 in
        -f|--follow)
            FOLLOW=true
            shift
            ;;
        -n|--lines)
            LINES="$2"
            shift 2
            ;;
        -s|--source)
            SOURCE="$2"
            shift 2
            ;;
        -l|--log-file)
            LOG_FILE="$2"
            shift 2
            ;;
        -e|--errors)
            ERRORS_ONLY=true
            shift
            ;;
        -w|--warnings)
            WARNINGS_ONLY=true
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1"
            usage
            exit 1
            ;;
    esac
done

# Colors
RED='\033[0;31m'
YELLOW='\033[1;33m'
GREEN='\033[0;32m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

show_file_logs() {
    if [ ! -f "$LOG_FILE" ]; then
        echo -e "${YELLOW}Warning: Log file not found: $LOG_FILE${NC}" >&2
        return
    fi
    
    echo -e "${BLUE}=== Log File: $LOG_FILE ===${NC}"
    
    if [ "$FOLLOW" = "true" ]; then
        if [ "$ERRORS_ONLY" = "true" ]; then
            tail -f "$LOG_FILE" | grep -i --line-buffered "error\|exception\|failed\|critical"
        elif [ "$WARNINGS_ONLY" = "true" ]; then
            tail -f "$LOG_FILE" | grep -i --line-buffered "warn\|error\|exception\|failed\|critical"
        else
            tail -f "$LOG_FILE"
        fi
    else
        if [ "$ERRORS_ONLY" = "true" ]; then
            tail -n "$LINES" "$LOG_FILE" | grep -i "error\|exception\|failed\|critical"
        elif [ "$WARNINGS_ONLY" = "true" ]; then
            tail -n "$LINES" "$LOG_FILE" | grep -i "warn\|error\|exception\|failed\|critical"
        else
            tail -n "$LINES" "$LOG_FILE"
        fi
    fi
}

show_journal_logs() {
    echo -e "${BLUE}=== Systemd Journal ===${NC}"
    
    if [ "$FOLLOW" = "true" ]; then
        if [ "$ERRORS_ONLY" = "true" ]; then
            sudo journalctl -u extract-messages -f | grep -i --line-buffered "error\|exception\|failed\|critical"
        elif [ "$WARNINGS_ONLY" = "true" ]; then
            sudo journalctl -u extract-messages -f | grep -i --line-buffered "warn\|error\|exception\|failed\|critical"
        else
            sudo journalctl -u extract-messages -f
        fi
    else
        if [ "$ERRORS_ONLY" = "true" ]; then
            sudo journalctl -u extract-messages -n "$LINES" | grep -i "error\|exception\|failed\|critical"
        elif [ "$WARNINGS_ONLY" = "true" ]; then
            sudo journalctl -u extract-messages -n "$LINES" | grep -i "warn\|error\|exception\|failed\|critical"
        else
            sudo journalctl -u extract-messages -n "$LINES"
        fi
    fi
}

# Main
if [ "$SOURCE" = "file" ]; then
    show_file_logs
elif [ "$SOURCE" = "journal" ]; then
    show_journal_logs
else
    # Show both
    if [ "$FOLLOW" = "true" ]; then
        echo -e "${GREEN}Following logs from both sources (Ctrl+C to stop)${NC}"
        # Use tail for file and journalctl for journal in parallel
        (show_file_logs &)
        show_journal_logs
    else
        show_file_logs
        echo ""
        show_journal_logs
    fi
fi




