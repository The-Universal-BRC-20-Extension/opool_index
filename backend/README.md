# OP_RETURN API Backend

Node.js/Express backend serving OP_RETURN data from PostgreSQL.

**Full documentation**: See [docs/BACKEND.md](../docs/BACKEND.md) for setup, API, indexes, and troubleshooting.

## Quick Start

```bash
npm install
cp env.example .env
# Edit .env with your DB credentials
npm start
```

Server runs on port 3000 by default (`OP_RETURN_API_PORT` env var).
