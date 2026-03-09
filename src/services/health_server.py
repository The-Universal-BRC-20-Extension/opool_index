"""
HTTP health check server for extraction daemon.

Provides HTTP endpoints for:
- Health checks
- Status information
- Metrics (Prometheus format)
"""

import json
import threading
from typing import Optional, Dict, Any
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

import structlog

logger = structlog.get_logger()


class HealthCheckHandler(BaseHTTPRequestHandler):
    """HTTP request handler for health checks and status."""
    
    daemon_instance: Optional[Any] = None
    
    def log_message(self, format, *args):
        """Override to use structlog."""
        logger.debug(
            "HTTP request",
            method=self.command,
            path=self.path,
            client=self.client_address[0]
        )
    
    def do_GET(self):
        """Handle GET requests."""
        parsed_path = urlparse(self.path)
        path = parsed_path.path
        
        if path == "/health":
            self._handle_health()
        elif path == "/status":
            self._handle_status()
        elif path == "/metrics":
            self._handle_metrics()
        elif path == "/ready":
            self._handle_ready()
        else:
            self._send_response(404, {"error": "Not found"})
    
    def _handle_health(self):
        """Handle /health endpoint."""
        if self.daemon_instance is None:
            self._send_response(503, {"status": "unhealthy", "reason": "daemon_not_initialized"})
            return
        
        try:
            health = self.daemon_instance._perform_health_check()
            status_code = 200 if health["healthy"] else 503
            self._send_response(status_code, health)
        except Exception as e:
            logger.error("Health check error", error=str(e))
            self._send_response(503, {"status": "unhealthy"})
    
    def _handle_status(self):
        """Handle /status endpoint."""
        if self.daemon_instance is None:
            self._send_response(503, {"error": "daemon_not_initialized"})
            return
        
        try:
            status = self.daemon_instance.get_status()
            self._send_response(200, status)
        except Exception as e:
            logger.error("Status check error", error=str(e))
            self._send_response(500, {"error": "internal_error"})
    
    def _handle_metrics(self):
        """Handle /metrics endpoint (Prometheus format)."""
        if self.daemon_instance is None:
            self._send_response(503, {"error": "daemon_not_initialized"})
            return
        
        try:
            status = self.daemon_instance.get_status()
            stats = status.get("statistics", {})
            health = status.get("health", {})
            
            metrics = []
            
            # Uptime
            metrics.append(f"extraction_daemon_uptime_seconds {stats.get('uptime_seconds', 0)}")
            
            # Blocks processed
            metrics.append(f"extraction_daemon_blocks_processed_total {stats.get('blocks_processed', 0)}")
            
            # Messages extracted
            metrics.append(f"extraction_daemon_messages_extracted_total {stats.get('messages_extracted', 0)}")
            
            # Errors
            metrics.append(f"extraction_daemon_errors_total {stats.get('errors', 0)}")
            
            # Health status
            health_value = 1 if health.get("healthy", False) else 0
            metrics.append(f"extraction_daemon_healthy {health_value}")
            
            # RPC connection
            rpc_value = 1 if health.get("rpc_connected", False) else 0
            metrics.append(f"extraction_daemon_rpc_connected {rpc_value}")
            
            # DB connection
            db_value = 1 if health.get("db_connected", False) else 0
            metrics.append(f"extraction_daemon_db_connected {db_value}")
            
            # Lag
            metrics.append(f"extraction_daemon_lag_blocks {health.get('lag_blocks', 0)}")
            
            # Current height
            if status.get("current_block_height"):
                metrics.append(f"extraction_daemon_current_block_height {status['current_block_height']}")
            
            # Last processed
            if status.get("last_processed_height") is not None:
                metrics.append(f"extraction_daemon_last_processed_height {status['last_processed_height']}")
            
            response_text = "\n".join(metrics) + "\n"
            self._send_response(200, response_text, content_type="text/plain")
        except Exception as e:
            logger.error("Metrics error", error=str(e))
            self._send_response(500, {"error": "internal_error"})
    
    def _handle_ready(self):
        """Handle /ready endpoint (Kubernetes readiness probe)."""
        if self.daemon_instance is None:
            self._send_response(503, {"status": "not_ready"})
            return
        
        try:
            status = self.daemon_instance.get_status()
            if status.get("running") and status.get("health", {}).get("healthy"):
                self._send_response(200, {"status": "ready"})
            else:
                self._send_response(503, {"status": "not_ready"})
        except Exception as e:
            logger.error("Readiness check error", error=str(e))
            self._send_response(503, {"status": "not_ready"})
    
    def _send_response(self, status_code: int, data: Any, content_type: str = "application/json"):
        """Send HTTP response."""
        self.send_response(status_code)
        
        if content_type == "application/json":
            response_body = json.dumps(data, indent=2).encode("utf-8")
        else:
            response_body = data.encode("utf-8") if isinstance(data, str) else str(data).encode("utf-8")
        
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(response_body)))
        self.end_headers()
        self.wfile.write(response_body)


class HealthCheckServer:
    """HTTP server for health checks."""
    
    def __init__(self, host: str = "127.0.0.1", port: int = 8080, daemon_instance: Optional[Any] = None):
        """
        Initialize health check server.
        
        Args:
            host: Server host
            port: Server port
            daemon_instance: ExtractionDaemon instance
        """
        self.host = host
        self.port = port
        self.server: Optional[HTTPServer] = None
        self.thread: Optional[threading.Thread] = None
        
        # Set daemon instance in handler
        HealthCheckHandler.daemon_instance = daemon_instance
    
    def start(self):
        """Start the health check server."""
        self.server = HTTPServer((self.host, self.port), HealthCheckHandler)
        
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            daemon=True,
            name="health-check-server"
        )
        self.thread.start()
        
        logger.info(
            "Health check server started",
            host=self.host,
            port=self.port
        )
    
    def stop(self):
        """Stop the health check server."""
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            logger.info("Health check server stopped")


def integrate_health_server(daemon_instance: Any, host: str = "127.0.0.1", port: int = 8080) -> HealthCheckServer:
    """
    Integrate health check server with daemon.
    
    Args:
        daemon_instance: ExtractionDaemon instance
        host: Server host
        port: Server port
        
    Returns:
        HealthCheckServer instance
    """
    server = HealthCheckServer(host=host, port=port, daemon_instance=daemon_instance)
    server.start()
    return server

