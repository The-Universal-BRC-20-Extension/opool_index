# Installation Requirements - Extract Messages Minimal

## System Prerequisites

### 1. Operating System
- **Linux** with **systemd** (Ubuntu 20.04+, Debian 11+, CentOS 8+, etc.)
- **Root** access (sudo) for installation

### 2. Python
- **Python 3.11+** installed
- **pip3** installed
- **pipenv** will be installed automatically if absent (via `pip3 install --user pipenv`)

Verification:
```bash
python3 --version  # Must be >= 3.11
pip3 --version
```

### 3. PostgreSQL
- **PostgreSQL 13+** installed and running
- Database created (default: `extract_messages`)
- PostgreSQL user with appropriate permissions

Verification:
```bash
sudo systemctl status postgresql
psql --version  # Must be >= 13
```

### 4. Bitcoin Core
- **Bitcoin Core** installed and running
- **RPC enabled** in `bitcoin.conf`:
  ```
  server=1
  rpcallowip=127.0.0.1
  ```
- **RPC Cookie** accessible (recommended):
  - Default path: `/var/lib/bitcoin/.bitcoin/.cookie`
  - Permissions: 600 (readable by `bitcoin` user)
- OR **User/Password RPC** configured (alternative)

Verification:
```bash
sudo systemctl status bitcoind  # or bitcoin-qt
bitcoin-cli getblockcount  # Must return a number
ls -l /var/lib/bitcoin/.bitcoin/.cookie  # If using cookie
```

### 5. Directory Structure
- **Installation directory**: `/opt/opool_index`
  - The project must be deployed in this directory before installation
  - The installation script verifies the existence of this directory

### 6. System User
- The **`bitcoin`** user will be created automatically by the installation script
- If the user already exists, it will be used as-is
- The user must have access to the Bitcoin RPC cookie (if used)

## Python Dependencies

Dependencies are managed by **Pipenv** via `Pipfile` (for production deployments) or alternatively via `pip` using `requirements.txt`.

The full list of dependencies and their pinned versions is maintained in:
- `Pipfile` / `Pipfile.lock` — for Pipenv-based deployments
- `requirements.txt` — for venv/pip-based deployments

Key dependencies include:
- `sqlalchemy` - ORM for PostgreSQL
- `psycopg2-binary` - PostgreSQL driver
- `python-bitcoinrpc` - Bitcoin RPC client
- `pydantic` / `pydantic-settings` - Data validation and settings management
- `structlog` - Structured logging
- `base58` - Base58 encoding
- `python-dotenv` - `.env` file management

## Required Configuration

### 1. `.env` File
Create `/opt/opool_index/.env` with:

**Option A: Cookie Authentication (Recommended)**
```bash
# Database
DB_USER=extract_user
DB_PASSWORD=secure_password
DB_HOST=localhost
DB_PORT=5432
DB_NAME=extract_messages

# Bitcoin RPC (Cookie)
BITCOIN_RPC_URL=http://localhost:8332
BITCOIN_RPC_COOKIE_FILE=/var/lib/bitcoin/.bitcoin/.cookie

# Logging
LOG_LEVEL=INFO
```

**Option B: User/Password Authentication**
```bash
# Database
DB_USER=extract_user
DB_PASSWORD=secure_password
DB_HOST=localhost
DB_PORT=5432
DB_NAME=extract_messages

# Bitcoin RPC (User/Password)
BITCOIN_RPC_URL=http://localhost:8332
BITCOIN_RPC_USER=bitcoinrpc
BITCOIN_RPC_PASSWORD=rpc_password

# Logging
LOG_LEVEL=INFO
```

### 2. Database
Initialize the database with the required tables:

```bash
# Create the database (if not already created)
sudo -u postgres createdb extract_messages || echo "Database already exists"

# Create the user
sudo -u postgres createuser extract_user || echo "User already exists"
sudo -u postgres psql -c "ALTER USER extract_user WITH PASSWORD 'secure_password';"
sudo -u postgres psql -c "GRANT ALL PRIVILEGES ON DATABASE extract_messages TO extract_user;"

# Create the tables
psql -U extract_user -d extract_messages -f /opt/opool_index/setup_database.sql
```

### 3. Permissions
- The `/opt/opool_index` directory must be readable and writable by the `bitcoin` user
- The `/var/log/extract-messages` directory will be created automatically with the correct permissions
- The Bitcoin RPC cookie must be readable by the `bitcoin` user (if used)

## Pre-Installation Checklist

Before running `install.sh`, verify:

- [ ] Linux system with systemd
- [ ] Python 3.11+ installed
- [ ] PostgreSQL 13+ installed and running
- [ ] Bitcoin Core installed and running with RPC enabled
- [ ] Project deployed in `/opt/opool_index`
- [ ] Root access available (sudo)
- [ ] PostgreSQL database created and initialized
- [ ] `.env` file configured (or ready to be created after installation)
- [ ] Bitcoin RPC cookie accessible (if using cookie authentication)

## Installation

Once all prerequisites are satisfied:

```bash
# 1. Deploy the project
sudo mkdir -p /opt/opool_index
sudo cp -r /path/to/opool_index/* /opt/opool_index/

# 2. Run the installation script
cd /opt/opool_index
sudo bash deploy/scripts/install.sh

# 3. Configure .env (if not already done)
sudo -u bitcoin nano /opt/opool_index/.env

# 4. Start the service
sudo systemctl start extract-messages
sudo systemctl enable extract-messages  # Auto-start on boot
```

## Important Notes

1. **Installation directory**: The script verifies that `/opt/opool_index` exists. If you wish to use a different directory, modify the `INSTALL_DIR` variable in `install.sh`.

2. **Service user**: By default, the `bitcoin` user is used. If you use a different user, modify `SERVICE_USER` in `install.sh` and ensure that user has access to the Bitcoin RPC cookie.

3. **Pipenv**: If `pipenv` is not installed globally, the script will install it for the `bitcoin` user in `~/.local/bin`. The systemd service configures the PATH to include this directory.

4. **Logs**: Logs are written to `/var/log/extract-messages/extract-messages.log` with automatic rotation via logrotate.

5. **Bitcoin RPC Cookie**: If you use cookie authentication, ensure that:
   - The file exists: `/var/lib/bitcoin/.bitcoin/.cookie`
   - Permissions are correct: `600`
   - The `bitcoin` user can read it

## Post-Installation Verification

```bash
# Verify service status
sudo systemctl status extract-messages

# Verify logs
sudo journalctl -u extract-messages -n 50

# Verify RPC connection
bitcoin-cli getblockcount

# Verify DB connection
psql -U extract_user -d extract_messages -c "SELECT COUNT(*) FROM messages;"
```
