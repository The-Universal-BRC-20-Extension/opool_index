"""
Status file writer for daemon monitoring.

Instead of HTTP server, writes status to a file that can be read by monitoring tools.
This is safer for production environments with many services.
"""

import json
import threading
import time
from pathlib import Path
from typing import Optional, Dict, Any
from datetime import datetime, timezone

import structlog
from src.utils.json_serializer import json_dump

logger = structlog.get_logger()


class StatusFileWriter:
    """
    Write daemon status to a file for monitoring.
    
    This is safer than HTTP server in production environments.
    """
    
    def __init__(self, status_file: str = "/tmp/extract-messages-status.json", update_interval: int = 30):
        """
        Initialize status file writer.
        
        Args:
            status_file: Path to status file
            update_interval: Seconds between updates
        """
        self.status_file = Path(status_file)
        self.update_interval = update_interval
        self.daemon_instance: Optional[Any] = None
        self.running = False
        self.thread: Optional[threading.Thread] = None
        self.lock = threading.Lock()
    
    def set_daemon(self, daemon_instance: Any):
        """Set daemon instance to monitor."""
        self.daemon_instance = daemon_instance
    
    def _serialize_dict(self, d: Dict[str, Any]) -> Dict[str, Any]:
        """Recursively serialize datetime objects in a dictionary."""
        result = {}
        for key, value in d.items():
            if isinstance(value, datetime):
                result[key] = value.isoformat()
            elif isinstance(value, dict):
                result[key] = self._serialize_dict(value)
            elif isinstance(value, list):
                result[key] = [
                    item.isoformat() if isinstance(item, datetime)
                    else self._serialize_dict(item) if isinstance(item, dict)
                    else item
                    for item in value
                ]
            else:
                result[key] = value
        return result
    
    def _write_status(self):
        """Write current status to file."""
        if self.daemon_instance is None:
            return
        
        try:
            status = self.daemon_instance.get_status()
            health = self.daemon_instance._perform_health_check()
            
            status_data = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "status": status,
                "health": health
            }
            
            # Write atomically (create temp file, then rename)
            temp_file = self.status_file.with_suffix('.tmp')
            with open(temp_file, 'w') as f:
                json_dump(status_data, f, indent=2)
            temp_file.replace(self.status_file)
            
            logger.debug(
                "Status file updated",
                status_file=str(self.status_file)
            )
        except Exception as e:
            logger.warning(
                "Failed to write status file",
                error=str(e),
                status_file=str(self.status_file)
            )
    
    def _update_loop(self):
        """Background thread for periodic status updates."""
        while self.running:
            try:
                self._write_status()
            except Exception as e:
                logger.error(
                    "Error in status update loop",
                    error=str(e)
                )
            
            time.sleep(self.update_interval)
    
    def start(self):
        """Start status file writer."""
        if self.running:
            return
        
        self.running = True
        self.thread = threading.Thread(
            target=self._update_loop,
            daemon=True,
            name="status-file-writer"
        )
        self.thread.start()
        
        logger.info(
            "Status file writer started",
            status_file=str(self.status_file),
            update_interval=self.update_interval
        )
    
    def stop(self):
        """Stop status file writer."""
        if not self.running:
            return
        
        self.running = False
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=5)
        
        # Write final status
        self._write_status()
        
        logger.info("Status file writer stopped")
    
    def read_status(self) -> Optional[Dict[str, Any]]:
        """
        Read current status from file.
        
        Returns:
            Status dictionary or None if file doesn't exist
        """
        if not self.status_file.exists():
            return None
        
        try:
            with open(self.status_file, 'r') as f:
                return json.load(f)
        except Exception as e:
            logger.warning(
                "Failed to read status file",
                error=str(e)
            )
            return None


def integrate_status_file(daemon_instance: Any, status_file: str = "/tmp/extract-messages-status.json") -> StatusFileWriter:
    """
    Integrate status file writer with daemon.
    
    Args:
        daemon_instance: ExtractionDaemon instance
        status_file: Path to status file
        
    Returns:
        StatusFileWriter instance
    """
    writer = StatusFileWriter(status_file=status_file)
    writer.set_daemon(daemon_instance)
    writer.start()
    return writer

