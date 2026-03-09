const express = require('express');
const cors = require('cors');
const { Pool } = require('pg');
require('dotenv').config();

const app = express();
const PORT = process.env.OP_RETURN_API_PORT || 3000;

// Store server instance for graceful shutdown
let server = null;

// Middleware
app.use(cors());
app.use(express.json());

// F-001: Simple Memory Rate Limiter (No external dependency)
const rateLimitMap = new Map();
const RATE_LIMIT_WINDOW = 60 * 1000; // 1 minute
const MAX_REQUESTS = 60; // 60 RPM

function rateLimiter(req, res, next) {
  const ip = req.ip || req.headers['x-forwarded-for'] || 'unknown';
  const now = Date.now();

  if (!rateLimitMap.has(ip)) {
    rateLimitMap.set(ip, { count: 1, resetTime: now + RATE_LIMIT_WINDOW });
    return next();
  }

  const record = rateLimitMap.get(ip);
  if (now > record.resetTime) {
    record.count = 1;
    record.resetTime = now + RATE_LIMIT_WINDOW;
    return next();
  }

  record.count++;
  if (record.count > MAX_REQUESTS) {
    return res.status(429).json({ error: 'Too many requests', retryAfter: '1 minute' });
  }
  next();
}

app.use('/api/', rateLimiter);

function serializeBigInt(obj) {
  if (obj === null || obj === undefined) {
    return obj;
  }
  if (obj instanceof Date) {
    return obj.toISOString();
  }
  if (typeof obj === 'bigint') {
    return obj.toString();
  }
  if (Array.isArray(obj)) {
    return obj.map(serializeBigInt);
  }
  if (typeof obj === 'object') {
    const result = {};
    for (const key in obj) {
      if (obj[key] instanceof Date) {
        result[key] = obj[key].toISOString();
      } else {
        result[key] = serializeBigInt(obj[key]);
      }
    }
    return result;
  }
  return obj;
}

// Database connection pool (PostgreSQL)
const pool = new Pool({
  host: process.env.DB_HOST || 'localhost',
  port: process.env.DB_PORT || 5432,
  user: process.env.DB_USER || 'extract_user',
  password: process.env.DB_PASSWORD || '',
  database: process.env.DB_NAME || 'extract_messages',
  max: 10, // Maximum number of clients in the pool
  idleTimeoutMillis: 30000,
  connectionTimeoutMillis: 2000,
});

// Helper function to convert hex to buffer
function hexToBuffer(hex) {
  return Buffer.from(hex, 'hex');
}

// Helper function to check if data is image
function isImageMimeType(mimeType) {
  return mimeType && mimeType.startsWith('image/');
}

// F-009: Safe error response - do not expose error.message in production
function sendServerError(res, error) {
  const isProd = process.env.NODE_ENV === 'production';
  res.status(500).json({
    error: 'Internal server error',
    ...(isProd ? {} : { message: error?.message })
  });
}

/**
 * GET /api/v1/op-return/messages
 * Get paginated list of OP_RETURN messages
 * Query params: limit, offset, sort (oldest/newest), search
 */
// Input validation constants (F-001: DoS protection)
const MAX_LIMIT = 100;
const MAX_OFFSET = 100000;

app.get('/api/v1/op-return/messages', async (req, res) => {
  try {
    const limit = Math.min(Math.max(parseInt(req.query.limit, 10) || 20, 1), MAX_LIMIT);
    const offset = Math.max(parseInt(req.query.offset, 10) || 0, 0);
    if (offset > MAX_OFFSET) {
      return res.status(400).json({ error: 'Offset too large' });
    }
    const sort = req.query.sort || 'newest'; // 'oldest' or 'newest'
    const search = req.query.search || '';

    // Build WHERE clause for search
    let whereClause = '';
    const params = [];
    let paramIndex = 1;
    
    if (search && search.trim().length >= 2) {
      const searchTerm = search.trim().slice(0, 500); // F-006: Cap search length
      
      // Use PostgreSQL full-text search with GIN index (very fast)
      // Uses trigram indexes for optimized LIKE/ILIKE search
      // Priority on decoded_text (index idx_decoded_text_trgm VALID)
      // Also searches raw_data_hex with lower priority
      // PostgreSQL will use BitmapOr to combine both indexes if available
      whereClause = `WHERE (
        decoded_text ILIKE $${paramIndex} OR 
        raw_data_hex ILIKE $${paramIndex}
      )`;
      params.push(`%${searchTerm}%`);
      paramIndex++;
      
      // Alternative: full-text search with tsvector (more precise but less flexible)
      // whereClause = `WHERE (
      //   to_tsvector('english', COALESCE(decoded_text, '')) @@ plainto_tsquery('english', $${paramIndex}) OR
      //   to_tsvector('english', COALESCE(raw_data_hex, '')) @@ plainto_tsquery('english', $${paramIndex})
      // )`;
      // params.push(searchTerm);
      // paramIndex++;
    } else if (search && search.trim().length < 2) {
      // Search term too short, return empty
      return res.json({
        messages: [],
        total: 0,
        limit: limit,
        offset: offset,
        sort: sort
      });
    }

    // Build ORDER BY clause
    const orderBy = sort === 'oldest' 
      ? 'ORDER BY op_return_number ASC' 
      : 'ORDER BY op_return_number DESC';

    // Get total count
    // OPTIMIZATION: For unfiltered queries, use estimate from pg_class
    // (instant instead of 8 seconds for COUNT(*) on 174M rows)
    let total;
    if (!whereClause) {
      // Fast estimate from PostgreSQL statistics
      const countEstimateResult = await pool.query(`
        SELECT reltuples::BIGINT as total 
        FROM pg_class 
        WHERE relname = 'messages'
      `);
      total = parseInt(countEstimateResult.rows[0].total) || 0;
    } else {
      // For searches, use COUNT with same CTE to use trigram indexes
      const countQuery = `
        WITH filtered_messages AS (
          SELECT op_return_number
          FROM messages
          ${whereClause}
        )
        SELECT COUNT(*) as total FROM filtered_messages
      `;
    const countResult = await pool.query(countQuery, params);
      total = parseInt(countResult.rows[0].total);
    }

    // Get messages
    // CRITICAL OPTIMIZATION: For searches, use CTE to force PostgreSQL
    // to use trigram indexes BEFORE sorting. Otherwise, PostgreSQL scans
    // op_return_number index and filters afterwards (very slow - 20s+).
    // With this approach: filter first with trigram index, then sort (fast - <100ms)
    const query = whereClause ? `
      WITH filtered_messages AS (
        SELECT 
          op_return_number,
          txid,
          vout_index,
          block_height,
          block_hash,
          tx_index,
          timestamp,
          raw_data_hex,
          data_size,
          decoded_text,
          is_human_readable,
          mime_type,
          encoding,
          protocol,
          creator_address,
          owner_address,
          created_at
        FROM messages
        ${whereClause}
      )
      SELECT * FROM filtered_messages
      ${orderBy}
      LIMIT $${paramIndex} OFFSET $${paramIndex + 1}
    ` : `
      SELECT 
        op_return_number,
        txid,
        vout_index,
        block_height,
        block_hash,
        tx_index,
        timestamp,
        raw_data_hex,
        data_size,
        decoded_text,
        is_human_readable,
        mime_type,
        encoding,
        protocol,
        creator_address,
        owner_address,
        created_at
      FROM messages
      ${orderBy}
      LIMIT $${paramIndex} OFFSET $${paramIndex + 1}
    `;
    
    const queryParams = [...params, limit, offset];
    
    // OPTIMIZATION: Use transaction for SET LOCAL random_page_cost
    // Forces PostgreSQL to use indexes (idx_op_return_number_desc and idx_decoded_text_trgm)
    // instead of Seq Scan (28s -> 0.06ms for ORDER BY, 3min -> 11ms for search)
    // Apply to ALL queries for optimal performance
    const client = await pool.connect();
    try {
      await client.query('BEGIN');
      await client.query('SET LOCAL random_page_cost = 1.1');
      
      // CRITICAL OPTIMIZATION: For searches, disable indexscan to force
      // use of trigram indexes (bitmap) instead of scanning op_return_number
      // Without this: 20s (scans 26M rows), With: 246ms (uses trigram index)
      if (whereClause) {
        await client.query('SET LOCAL enable_indexscan = off');
      }
      
      const messagesResult = await client.query(query, queryParams);
      await client.query('COMMIT');
    } catch (error) {
      await client.query('ROLLBACK');
      throw error;
    } finally {
      client.release();
    }
    const messages = messagesResult.rows;
    
    // Convert timestamps to ISO strings
    const formattedMessages = messages.map(msg => ({
      ...msg,
      timestamp: msg.timestamp ? new Date(msg.timestamp).toISOString() : null,
      created_at: msg.created_at ? new Date(msg.created_at).toISOString() : null
    }));

    res.json({
      messages: serializeBigInt(formattedMessages),
      total: Number(total),
      limit: limit,
      offset: offset,
      sort: sort
    });
  } catch (error) {
    console.error('Error fetching messages:', error);
    sendServerError(res, error);
  }
});

/**
 * GET /api/v1/op-return/:op_return_number
 * Get a specific OP_RETURN message by number
 */
app.get('/api/v1/op-return/:op_return_number', async (req, res) => {
  try {
    const opReturnNumber = parseInt(req.params.op_return_number, 10);
    if (isNaN(opReturnNumber) || opReturnNumber < 1 || opReturnNumber > Number.MAX_SAFE_INTEGER) {
      return res.status(400).json({ error: 'Invalid op_return_number' });
    }

    const query = `
      SELECT 
        op_return_number,
        txid,
        vout_index,
        block_height,
        block_hash,
        tx_index,
        timestamp,
        raw_data_hex,
        data_size,
        decoded_text,
        is_human_readable,
        mime_type,
        encoding,
        protocol,
        creator_address,
        owner_address,
        created_at
      FROM messages
      WHERE op_return_number = $1
    `;

    const results = await pool.query(query, [opReturnNumber]);

    if (results.rows.length === 0) {
      return res.status(404).json({ error: 'Message not found' });
    }

    const message = results.rows[0];
    const formattedMessage = {
      ...message,
      timestamp: message.timestamp ? new Date(message.timestamp).toISOString() : null,
      created_at: message.created_at ? new Date(message.created_at).toISOString() : null
    };

    res.json(serializeBigInt(formattedMessage));
  } catch (error) {
    console.error('Error fetching message:', error);
    sendServerError(res, error);
  }
});

/**
 * GET /api/v1/op-return/tx/:txid
 * Get OP_RETURN message by transaction ID
 */
app.get('/api/v1/op-return/tx/:txid', async (req, res) => {
  try {
    const txid = req.params.txid;
    
    if (!txid || !/^[0-9a-fA-F]{64}$/.test(txid)) {
      return res.status(400).json({ error: 'Invalid txid' });
    }

    const query = `
      SELECT 
        op_return_number,
        txid,
        vout_index,
        block_height,
        block_hash,
        tx_index,
        timestamp,
        raw_data_hex,
        data_size,
        decoded_text,
        is_human_readable,
        mime_type,
        encoding,
        protocol,
        creator_address,
        owner_address,
        created_at
      FROM messages
      WHERE txid = $1
      ORDER BY vout_index ASC
      LIMIT 1
    `;

    const results = await pool.query(query, [txid]);

    if (results.rows.length === 0) {
      return res.status(404).json({ error: 'No OP_RETURN found for this transaction' });
    }

    const message = results.rows[0];
    const formattedMessage = {
      ...message,
      timestamp: message.timestamp ? new Date(message.timestamp).toISOString() : null,
      created_at: message.created_at ? new Date(message.created_at).toISOString() : null
    };

    res.json(serializeBigInt(formattedMessage));
  } catch (error) {
    console.error('Error fetching message by txid:', error);
    sendServerError(res, error);
  }
});

/**
 * GET /api/v1/op-return/:op_return_number/preview
 * Get preview data (image or raw data) for a message
 */
app.get('/api/v1/op-return/:op_return_number/preview', async (req, res) => {
  try {
    const opReturnNumber = parseInt(req.params.op_return_number, 10);
    if (isNaN(opReturnNumber) || opReturnNumber < 1 || opReturnNumber > Number.MAX_SAFE_INTEGER) {
      return res.status(400).json({ error: 'Invalid op_return_number' });
    }

    const query = `
      SELECT 
        raw_data_hex,
        mime_type,
        data_size,
        is_human_readable,
        decoded_text
      FROM messages
      WHERE op_return_number = $1
    `;

    const results = await pool.query(query, [opReturnNumber]);

    if (results.rows.length === 0) {
      return res.status(404).json({ error: 'Message not found' });
    }

    const message = results.rows[0];
    let dataBuffer;
    try {
      if (!message.raw_data_hex || !/^[0-9a-fA-F]*$/.test(message.raw_data_hex)) {
        return res.status(500).json({ error: 'Invalid raw data' });
      }
      dataBuffer = hexToBuffer(message.raw_data_hex);
    } catch (e) {
      console.error('Preview hex decode error:', e.message);
      return res.status(500).json({ error: 'Failed to decode preview data' });
    }

    // Set appropriate Content-Type
    if (message.mime_type) {
      res.setHeader('Content-Type', message.mime_type);
    } else if (message.is_human_readable && message.decoded_text) {
      res.setHeader('Content-Type', 'text/plain; charset=utf-8');
      return res.send(message.decoded_text);
    } else {
      res.setHeader('Content-Type', 'application/octet-stream');
    }

    // Set cache headers
    res.setHeader('Cache-Control', 'public, max-age=31536000'); // 1 year cache

    res.send(dataBuffer);
  } catch (error) {
    console.error('Error fetching preview:', error);
    sendServerError(res, error);
  }
});

// Health check endpoint
app.get('/health', async (req, res) => {
  try {
    await pool.query('SELECT 1');
    res.json({ status: 'ok', database: 'connected' });
  } catch (error) {
    res.status(500).json({
      status: 'error',
      database: 'disconnected',
      ...(process.env.NODE_ENV === 'production' ? {} : { error: error.message })
    });
  }
});

// Start server with error handling for EADDRINUSE (nodemon restarts)
server = app.listen(PORT, () => {
  console.log(`OP_RETURN API server running on port ${PORT}`);
  console.log(`Environment: ${process.env.NODE_ENV || 'development'}`);
});

// Handle EADDRINUSE error (port already in use - common with nodemon)
server.on('error', (err) => {
  if (err.code === 'EADDRINUSE') {
    console.error(`\n⚠️  Port ${PORT} is already in use.`);
    console.error('This usually happens when nodemon restarts before the previous process exits.');
    console.error('Waiting 2 seconds and retrying...\n');
    
    // Wait 2 seconds and retry
    setTimeout(() => {
      server = app.listen(PORT, () => {
        console.log(`✅ OP_RETURN API server started successfully on port ${PORT} (retry)`);
        console.log(`Environment: ${process.env.NODE_ENV || 'development'}`);
      });
      
      server.on('error', (retryErr) => {
        if (retryErr.code === 'EADDRINUSE') {
          console.error(`\n❌ Port ${PORT} is still in use after retry.`);
          console.error('Please stop the previous process manually:');
          console.error(`  lsof -ti:${PORT} | xargs kill -9`);
          console.error('Or use: ./manage-demo.sh restart-backend\n');
          process.exit(1);
        } else {
          console.error('Server error:', retryErr);
          process.exit(1);
        }
      });
    }, 2000);
  } else {
    console.error('Server error:', err);
    process.exit(1);
  }
});

// Graceful shutdown
const gracefulShutdown = async (signal) => {
  console.log(`${signal} signal received: closing HTTP server`);
  
  // Close server immediately to free the port
  if (server) {
    server.close(() => {
      console.log('HTTP server closed');
    });
  }
  
  // Close database pool
  await pool.end();
  console.log('Database pool closed');
  
  process.exit(0);
};

process.on('SIGTERM', () => gracefulShutdown('SIGTERM'));
process.on('SIGINT', () => gracefulShutdown('SIGINT')); // Handle Ctrl+C

// Handle pool errors (F-010: node-pg Pool emits only (err), not (err, client))
pool.on('error', (err) => {
  console.error('Unexpected error on idle client', err);
  process.exit(-1);
});
