#!/bin/bash
set -euo pipefail

# Configuration
SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_DIR="/opt/opool_index"
SERVICE_NAME="extract-messages"
OWNER_USER="bitcoin"

# Pre-deployment checks
if [[ ! -d "$SOURCE_DIR" ]]; then
    echo "[ERROR] Source directory not found: $SOURCE_DIR" >&2
    exit 1
fi

if ! id "$OWNER_USER" &>/dev/null; then
    echo "[ERROR] User '$OWNER_USER' not found" >&2
    exit 1
fi

# Create target directory if needed
sudo mkdir -p "$TARGET_DIR"

# Deploy with exclusion of unnecessary files
echo "[DEPLOY] Deploying to $TARGET_DIR..."
sudo rsync -av --delete \
    --exclude='.git' \
    --exclude='__pycache__' \
    --exclude='*.pyc' \
    --exclude='*.pyo' \
    --exclude='.env.local' \
    --exclude='.vscode' \
    --exclude='.idea' \
    --exclude='*.swp' \
    --exclude='*.swo' \
    --exclude='.DS_Store' \
    --exclude='*.log' \
    --exclude='*.sql.gz' \
    --exclude='*.csv' \
    "$SOURCE_DIR/" "$TARGET_DIR/"

# Set permissions
echo "[INFO] Configuring permissions..."
sudo chown -R "$OWNER_USER:$OWNER_USER" "$TARGET_DIR"

# Install systemd service if it does not exist
SYSTEMD_DIR="/etc/systemd/system"
SERVICE_FILE="$SYSTEMD_DIR/${SERVICE_NAME}.service"

if ! systemctl list-unit-files | grep -q "^${SERVICE_NAME}.service"; then
    echo "[INFO] Installing systemd service..."
    
    if [[ ! -f "$TARGET_DIR/deploy/systemd/${SERVICE_NAME}.service" ]]; then
        echo "[ERROR] Service file not found: $TARGET_DIR/deploy/systemd/${SERVICE_NAME}.service" >&2
        exit 1
    fi
    
    sudo cp "$TARGET_DIR/deploy/systemd/${SERVICE_NAME}.service" "$SERVICE_FILE"
    sudo chmod 644 "$SERVICE_FILE"
    sudo systemctl daemon-reload
    sudo systemctl enable "${SERVICE_NAME}.service"
    
    echo "[OK] Systemd service installed and enabled"
else
    # Update service if source file has changed
    if [[ -f "$TARGET_DIR/deploy/systemd/${SERVICE_NAME}.service" ]]; then
        if ! sudo cmp -s "$TARGET_DIR/deploy/systemd/${SERVICE_NAME}.service" "$SERVICE_FILE"; then
            echo "[INFO] Updating systemd service..."
            sudo cp "$TARGET_DIR/deploy/systemd/${SERVICE_NAME}.service" "$SERVICE_FILE"
            sudo chmod 644 "$SERVICE_FILE"
            sudo systemctl daemon-reload
            echo "[OK] Systemd service updated"
        fi
    fi
fi

# Pre-restart checks
echo "[INFO] Running pre-restart checks..."

# Verify .env exists
if [[ ! -f "$TARGET_DIR/.env" ]]; then
    echo "[WARNING] .env file not found in $TARGET_DIR" >&2
    echo "   The service requires an .env file with configuration" >&2
fi

# Verify pipenv is available
if ! sudo -u "$OWNER_USER" command -v pipenv &>/dev/null && ! command -v pipenv &>/dev/null; then
    echo "[WARNING] pipenv not found in PATH" >&2
    echo "   Ensure pipenv is installed for user $OWNER_USER" >&2
fi

# Verify log directory exists
LOG_DIR="/var/log/extract-messages"
if [[ ! -d "$LOG_DIR" ]]; then
    echo "[INFO] Creating log directory: $LOG_DIR"
    sudo mkdir -p "$LOG_DIR"
    sudo chown "$OWNER_USER:$OWNER_USER" "$LOG_DIR"
fi

# Restart the service
echo "[INFO] Restarting service '$SERVICE_NAME'..."
sudo systemctl daemon-reload
sudo systemctl restart "$SERVICE_NAME"

# Verify status
sleep 3
if systemctl is-active --quiet "$SERVICE_NAME"; then
    echo "[OK] Service '$SERVICE_NAME' started successfully"
    echo ""
    echo "[INFO] Displaying logs (Ctrl+C to exit)..."
    sudo journalctl -u "$SERVICE_NAME" -f
else
    echo "[ERROR] Service '$SERVICE_NAME' failed to start correctly" >&2
    echo ""
    echo "[INFO] Service status:"
    sudo systemctl status "$SERVICE_NAME" --no-pager -l || true
    echo ""
    echo "[INFO] Last error logs:"
    sudo journalctl -u "$SERVICE_NAME" -n 50 --no-pager || true
    echo ""
    echo "[INFO] Check the logs above to identify the issue"
    exit 1
fi
