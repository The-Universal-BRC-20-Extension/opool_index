"""
Daemon service for continuous OP_RETURN message extraction.

This service runs continuously, monitoring the blockchain and extracting
new messages as blocks are added. It includes:
- Automatic recovery from errors
- Health checks
- Graceful shutdown
- Monitoring and metrics
"""

import signal
import time
import threading
from typing import Optional, Dict, Any
from datetime import datetime, timezone

import structlog
from sqlalchemy.orm import Session

from src.config import settings
from src.models.bitcoin_rpc import BitcoinRPCService
from src.models.processed_block import ProcessedBlock
from src.database.connection import SessionLocal

logger = structlog.get_logger()


class ExtractionDaemon:
    """
    Daemon service for continuous message extraction.
    
    Features:
    - Continuous monitoring of blockchain
    - Automatic recovery from errors
    - Health check endpoint
    - Graceful shutdown
    - Metrics collection
    """
    
    def __init__(
        self,
        db_session: Optional[Session] = None,
        bitcoin_rpc: Optional[BitcoinRPCService] = None,
        poll_interval: int = 60,
        batch_size: int = 1000,
        checkpoint_interval: int = 100,
        max_workers: int = 1,  # Default: sequential (parallel not tested/validated)
        skip_creator_address: bool = False
    ):
        """
        Initialize extraction daemon.
        
        Args:
            db_session: Database session (created if None)
            bitcoin_rpc: Bitcoin RPC service (created if None)
            poll_interval: Seconds between blockchain checks
            batch_size: Batch size for database inserts
            checkpoint_interval: Blocks between checkpoints
            max_workers: Parallel workers (1 = sequential)
            skip_creator_address: Skip creator address extraction
        """
        self.db = db_session or SessionLocal()
        self.rpc = bitcoin_rpc or BitcoinRPCService()
        self.poll_interval = poll_interval
        self.batch_size = batch_size
        self.checkpoint_interval = checkpoint_interval
        self.max_workers = max_workers
        self.skip_creator_address = skip_creator_address
        
        self.extractor = MessageExtractor(
            bitcoin_rpc=self.rpc,
            skip_creator_address=skip_creator_address
        )
        
        # State management
        self.running = False
        self.shutdown_requested = False
        self.current_block_height = None
        self.last_processed_height = None
        self.last_checkpoint_time = None
        
        # Statistics
        self.stats = {
            "start_time": None,
            "blocks_processed": 0,
            "messages_extracted": 0,
            "errors": 0,
            "last_error": None,
            "last_success_time": None,
            "uptime_seconds": 0
        }
        
        # Health check state
        self.health_status = {
            "healthy": False,
            "last_check": None,
            "rpc_connected": False,
            "db_connected": False,
            "lag_blocks": 0
        }
        
        # Threading
        self.extraction_thread: Optional[threading.Thread] = None
        self.health_check_thread: Optional[threading.Thread] = None
        self.lock = threading.Lock()
        
        # Setup signal handlers
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
        
        self.logger = logger
    
    def _signal_handler(self, signum, frame):
        """Handle shutdown signals gracefully."""
        self.logger.info(
            "Shutdown signal received",
            signal=signum,
            signal_name=signal.Signals(signum).name
        )
        self.shutdown_requested = True
        self.running = False
    
    def _get_last_processed_block_height(self) -> Optional[int]:
        """Get last processed block height from database."""
        try:
            result = self.db.query(
                ProcessedBlock.height
            ).order_by(
                ProcessedBlock.height.desc()
            ).first()
            
            if result:
                return result[0]
        except Exception as e:
            self.logger.warning(
                "Failed to query last processed block height",
                error=str(e)
            )
        return None
    
    def _get_current_blockchain_height(self) -> Optional[int]:
        """Get current blockchain height from RPC."""
        try:
            return self.rpc.get_block_count()
        except Exception as e:
            self.logger.error(
                "Failed to get blockchain height",
                error=str(e)
            )
            return None
    
    def _perform_health_check(self) -> Dict[str, Any]:
        """
        Perform health check on all components.
        
        Returns:
            Health status dictionary
        """
        health = {
            "healthy": True,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "components": {}
        }
        
        # Check RPC connection
        try:
            rpc_height = self.rpc.get_block_count()
            health["components"]["rpc"] = {
                "status": "healthy",
                "block_height": rpc_height
            }
            self.health_status["rpc_connected"] = True
        except Exception as e:
            health["healthy"] = False
            health["components"]["rpc"] = {
                "status": "unhealthy",
                "error": str(e)
            }
            self.health_status["rpc_connected"] = False
        
        # Check database connection
        try:
            from sqlalchemy import text
            result = self.db.execute(text("SELECT 1"))
            result.fetchone()  # Consume result
            health["components"]["database"] = {
                "status": "healthy"
            }
            self.health_status["db_connected"] = True
        except Exception as e:
            health["healthy"] = False
            health["components"]["database"] = {
                "status": "unhealthy",
                "error": str(e)
            }
            self.health_status["db_connected"] = False
        
        # Check processing lag
        if self.last_processed_height and self.current_block_height:
            lag = self.current_block_height - self.last_processed_height
            health["components"]["processing"] = {
                "status": "healthy" if lag < 10 else "lagging",
                "lag_blocks": lag,
                "last_processed": self.last_processed_height,
                "current_height": self.current_block_height
            }
            self.health_status["lag_blocks"] = lag
        else:
            health["components"]["processing"] = {
                "status": "unknown",
                "last_processed": self.last_processed_height,
                "current_height": self.current_block_height
            }
        
        # Update health status
        self.health_status["healthy"] = health["healthy"]
        self.health_status["last_check"] = datetime.now(timezone.utc)
        
        return health
    
    def _health_check_loop(self):
        """Background thread for periodic health checks."""
        while self.running:
            try:
                health = self._perform_health_check()
                if not health["healthy"]:
                    self.logger.warning(
                        "Health check failed",
                        health=health
                    )
                else:
                    self.logger.debug(
                        "Health check passed",
                        lag_blocks=self.health_status["lag_blocks"]
                    )
            except Exception as e:
                self.logger.error(
                    "Health check error",
                    error=str(e)
                )
            
            time.sleep(settings.HEALTH_CHECK_INTERVAL)
    
    def _extract_new_blocks(self):
        """
        Extract messages from new blocks.
        
        This method runs in a loop, checking for new blocks and extracting
        messages from them.
        """
        from scripts.extract_messages import MessageExtractionService
        
        extraction_service = MessageExtractionService(
            db_session=self.db,
            bitcoin_rpc=self.rpc,
            skip_creator_address=self.skip_creator_address
        )
        
        # Initialize from last processed block
        self.last_processed_height = self._get_last_processed_block_height()
        if self.last_processed_height is None:
            self.last_processed_height = -1  # Start from block 0
        
        processing_mode = "parallel" if self.max_workers > 1 else "sequential"
        if self.max_workers > 1:
            self.logger.warning(
                "Parallel processing enabled - NOT FULLY TESTED",
                max_workers=self.max_workers
            )
        
        self.logger.info(
            "Starting continuous extraction",
            last_processed_height=self.last_processed_height,
            poll_interval=self.poll_interval,
            max_workers=self.max_workers,
            processing_mode=processing_mode
        )
        
        consecutive_errors = 0
        max_consecutive_errors = 5
        
        while self.running and not self.shutdown_requested:
            try:
                # Get current blockchain height
                self.current_block_height = self._get_current_blockchain_height()
                
                if self.current_block_height is None:
                    self.logger.warning(
                        "Failed to get blockchain height, retrying...",
                        consecutive_errors=consecutive_errors
                    )
                    consecutive_errors += 1
                    if consecutive_errors >= max_consecutive_errors:
                        self.logger.error(
                            "Too many consecutive errors, stopping",
                            consecutive_errors=consecutive_errors
                        )
                        break
                    time.sleep(self.poll_interval)
                    continue
                
                # Check if there are new blocks
                if self.current_block_height > self.last_processed_height:
                    blocks_to_process = self.current_block_height - self.last_processed_height
                    
                    self.logger.info(
                        "New blocks detected",
                        last_processed=self.last_processed_height,
                        current_height=self.current_block_height,
                        blocks_to_process=blocks_to_process
                    )
                    
                    # Process new blocks
                    start_height = self.last_processed_height + 1
                    end_height = self.current_block_height
                    
                    try:
                        if self.max_workers > 1:
                            extraction_service.extract_from_block_range_parallel(
                                start_height=start_height,
                                end_height=end_height,
                                batch_size=self.batch_size,
                                checkpoint_interval=self.checkpoint_interval,
                                resume_from_db=False,
                                max_workers=self.max_workers
                            )
                        else:
                            extraction_service.extract_from_block_range(
                                start_height=start_height,
                                end_height=end_height,
                                batch_size=self.batch_size,
                                checkpoint_interval=self.checkpoint_interval,
                                resume_from_db=False
                            )
                        
                        # Update last processed height
                        self.last_processed_height = self._get_last_processed_block_height()
                        if self.last_processed_height is None:
                            self.last_processed_height = end_height
                        
                        # Update statistics
                        self.stats["blocks_processed"] += blocks_to_process
                        self.stats["last_success_time"] = datetime.now(timezone.utc)
                        consecutive_errors = 0
                        
                        self.logger.info(
                            "Blocks processed successfully",
                            processed_height=self.last_processed_height,
                            blocks_processed=blocks_to_process
                        )
                        
                    except Exception as e:
                        self.logger.error(
                            "Error during block extraction",
                            error=str(e),
                            start_height=start_height,
                            end_height=end_height
                        )
                        self.stats["errors"] += 1
                        self.stats["last_error"] = {
                            "error": str(e),
                            "timestamp": datetime.now(timezone.utc).isoformat()
                        }
                        consecutive_errors += 1
                        
                        if consecutive_errors >= max_consecutive_errors:
                            self.logger.error(
                                "Too many consecutive errors, stopping",
                                consecutive_errors=consecutive_errors
                            )
                            break
                else:
                    # No new blocks, wait before next check
                    self.logger.debug(
                        "No new blocks, waiting...",
                        current_height=self.current_block_height,
                        last_processed=self.last_processed_height
                    )
                
                # Wait before next check
                time.sleep(self.poll_interval)
                
            except KeyboardInterrupt:
                self.logger.info("Interrupted by user")
                break
            except Exception as e:
                self.logger.error(
                    "Unexpected error in extraction loop",
                    error=str(e)
                )
                self.stats["errors"] += 1
                consecutive_errors += 1
                
                if consecutive_errors >= max_consecutive_errors:
                    self.logger.error(
                        "Too many consecutive errors, stopping",
                        consecutive_errors=consecutive_errors
                    )
                    break
                
                time.sleep(self.poll_interval)
    
    def get_status(self) -> Dict[str, Any]:
        """
        Get current daemon status.
        
        Returns:
            Status dictionary with statistics and health
        """
        uptime = 0
        if self.stats["start_time"]:
            uptime = (datetime.now(timezone.utc) - self.stats["start_time"]).total_seconds()
        
        # Convert datetime objects to ISO format strings for JSON serialization
        stats_serialized = {}
        for key, value in self.stats.items():
            if isinstance(value, datetime):
                stats_serialized[key] = value.isoformat()
            else:
                stats_serialized[key] = value
        
        health_serialized = {}
        for key, value in self.health_status.items():
            if isinstance(value, datetime):
                health_serialized[key] = value.isoformat()
            else:
                health_serialized[key] = value
        
        return {
            "running": self.running,
            "shutdown_requested": self.shutdown_requested,
            "statistics": {
                **stats_serialized,
                "uptime_seconds": int(uptime)
            },
            "health": health_serialized,
            "current_block_height": self.current_block_height,
            "last_processed_height": self.last_processed_height
        }
    
    def start(self):
        """Start the daemon service."""
        if self.running:
            self.logger.warning("Daemon already running")
            return
        
        self.logger.info(
            "Starting extraction daemon",
            poll_interval=self.poll_interval,
            batch_size=self.batch_size,
            max_workers=self.max_workers
        )
        
        self.running = True
        self.shutdown_requested = False
        self.stats["start_time"] = datetime.now(timezone.utc)
        
        # Start health check thread
        self.health_check_thread = threading.Thread(
            target=self._health_check_loop,
            daemon=True,
            name="health-check"
        )
        self.health_check_thread.start()
        
        # Start extraction in main thread (blocking)
        try:
            self._extract_new_blocks()
        finally:
            self.stop()
    
    def stop(self):
        """Stop the daemon service gracefully."""
        if not self.running:
            return
        
        self.logger.info("Stopping extraction daemon")
        self.running = False
        self.shutdown_requested = True
        
        # Wait for threads to finish
        if self.health_check_thread and self.health_check_thread.is_alive():
            self.health_check_thread.join(timeout=5)
        
        # Close connections
        try:
            self.db.close()
        except Exception as e:
            self.logger.warning(
                "Error closing database connection",
                error=str(e)
            )
        
        try:
            self.rpc.close()
        except Exception as e:
            self.logger.warning(
                "Error closing RPC connection",
                error=str(e)
            )
        
        self.logger.info(
            "Daemon stopped",
            final_stats=self.stats
        )


