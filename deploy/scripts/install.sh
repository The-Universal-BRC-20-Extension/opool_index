#!/bin/bash
#
# Installation script for Extract Messages Minimal daemon
#
# This script installs the daemon as a systemd service
#

set -e

# Configuration
INSTALL_DIR="/opt/opool_index"
SERVICE_USER="bitcoin"
SERVICE_GROUP="bitcoin"
SYSTEMD_DIR="/etc/systemd/system"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo_info() {
    echo -e "${GREEN}[INFO]${NC} $1"
}

echo_warn() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

echo_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# Check if running as root
if [ "$EUID" -ne 0 ]; then 
    echo_error "Please run as root (use sudo)"
    exit 1
fi

# Check if install directory exists
if [ ! -d "$INSTALL_DIR" ]; then
    echo_error "Install directory does not exist: $INSTALL_DIR"
    echo_info "Please ensure the project is cloned/copied to $INSTALL_DIR"
    exit 1
fi

# Create service user if it doesn't exist
if ! id "$SERVICE_USER" &>/dev/null; then
    echo_info "Creating service user: $SERVICE_USER"
    useradd -r -s /bin/bash -d "$INSTALL_DIR" "$SERVICE_USER" || true
fi

# Set ownership
echo_info "Setting ownership..."
chown -R "$SERVICE_USER:$SERVICE_GROUP" "$INSTALL_DIR"

# Create log directory
LOG_DIR="/var/log/extract-messages"
echo_info "Creating log directory: $LOG_DIR"
mkdir -p "$LOG_DIR"
chown "$SERVICE_USER:$SERVICE_GROUP" "$LOG_DIR"
chmod 755 "$LOG_DIR"

# Install pipenv if not present
if ! command -v pipenv &> /dev/null; then
    echo_info "Installing pipenv..."
    sudo -u "$SERVICE_USER" pip3 install --user pipenv
    export PATH="$HOME/.local/bin:$PATH"
fi

# Install dependencies with pipenv
echo_info "Installing Python dependencies with pipenv..."
cd "$INSTALL_DIR"
sudo -u "$SERVICE_USER" pipenv install --deploy

# Install systemd service
echo_info "Installing systemd service..."
cp "$INSTALL_DIR/deploy/systemd/extract-messages.service" "$SYSTEMD_DIR/"
chmod 644 "$SYSTEMD_DIR/extract-messages.service"

# Install logrotate configuration
if [ -d "/etc/logrotate.d" ]; then
    echo_info "Installing logrotate configuration..."
    cp "$INSTALL_DIR/deploy/scripts/logrotate-extract-messages" /etc/logrotate.d/extract-messages
    chmod 644 /etc/logrotate.d/extract-messages
fi

# Reload systemd
echo_info "Reloading systemd..."
systemctl daemon-reload

# Enable service
echo_info "Enabling service..."
systemctl enable extract-messages.service

echo_info "Installation complete!"
echo_info ""
echo_info "Next steps:"
echo_info "1. Configure .env file at $INSTALL_DIR/.env"
echo_info "2. Start the service: systemctl start extract-messages"
echo_info "3. Check status: systemctl status extract-messages"
echo_info "4. View logs: journalctl -u extract-messages -f"

