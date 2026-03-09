#!/usr/bin/env python3
"""
Main entry point for extraction daemon.

Production-ready daemon for continuous OP_RETURN message extraction.
Uses status file for monitoring (no HTTP server).
"""

import sys
import signal
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.services.daemon_service import ExtractionDaemon
from src.services.status_file import integrate_status_file
from src.config import settings
from src.utils.logging_config import setup_logging, get_log_file_path
import structlog
import logging

logger = structlog.get_logger()


def main():
    """Main entry point."""
    import argparse
    
    parser = argparse.ArgumentParser(
        description="Continuous OP_RETURN message extraction daemon"
    )
    parser.add_argument(
        "--poll-interval",
        type=int,
        default=60,
        help="Seconds between blockchain checks (default: 60)"
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=1000,
        help="Batch size for database inserts (default: 1000)"
    )
    parser.add_argument(
        "--checkpoint-interval",
        type=int,
        default=100,
        help="Blocks between checkpoints (default: 100)"
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=1,
        help="Parallel workers (Temporarily disabled - always 1 for safety)"
    )

    parser.add_argument(
        "--skip-creator-address",
        action="store_true",
        help="Skip creator address extraction"
    )
    parser.add_argument(
        "--status-file",
        type=str,
        default="/tmp/extract-messages-status.json",
        help="Path to status file for monitoring (default: /tmp/extract-messages-status.json)"
    )
    parser.add_argument(
        "--no-status-file",
        action="store_true",
        help="Disable status file writing"
    )
    
    parser.add_argument(
        "--log-file",
        type=str,
        default=None,
        help="Log file path (default: /var/log/extract-messages/extract-messages.log)"
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default=None,
        help="Log level (default: from settings or INFO)"
    )
    parser.add_argument(
        "--no-log-file",
        action="store_true",
        help="Disable file logging (only stdout/journalctl)"
    )
    
    args = parser.parse_args()
    
    # Setup logging (to file and stdout)
    log_file = None if args.no_log_file else (args.log_file or settings.LOG_FILE)
    if not log_file and not args.no_log_file:
        # Auto-generate log file path
        log_dir = Path(settings.LOG_DIR) if settings.LOG_DIR else Path("/var/log/extract-messages")
        log_file = str(log_dir / "extract-messages.log")
    
    setup_logging(
        log_level=args.log_level,
        log_file=log_file,
        log_to_stdout=settings.LOG_TO_STDOUT
    )
    
    # Log the log file location
    log_path = get_log_file_path()
    if log_path:
        logger.info(
            "Logging configured",
            log_file=str(log_path),
            log_level=args.log_level or settings.LOG_LEVEL
        )
    
    # Safety: force 1 worker for sequential numbering integrity
    if args.max_workers > 1:
        logger.warning(
            "Parallel processing is currently disabled to ensure sequential numbering integrity",
            requested_workers=args.max_workers,
            effective_workers=1
        )
        args.max_workers = 1
    
    # Create daemon

    daemon = ExtractionDaemon(
        poll_interval=args.poll_interval,
        batch_size=args.batch_size,
        checkpoint_interval=args.checkpoint_interval,
        max_workers=args.max_workers,
        skip_creator_address=args.skip_creator_address
    )
    
    # Start status file writer (production-safe, no HTTP server)
    status_writer = None
    if not args.no_status_file:
        try:
            status_writer = integrate_status_file(
                daemon_instance=daemon,
                status_file=args.status_file
            )
        except Exception as e:
            logger.warning(
                "Failed to start status file writer",
                error=str(e)
            )
    
    try:
        daemon.start()
    except KeyboardInterrupt:
        logger.info("Interrupted by user")
    except Exception as e:
        logger.error("Daemon error", error=str(e))
        sys.exit(1)
    finally:
        if status_writer:
            status_writer.stop()
        daemon.stop()


if __name__ == "__main__":
    main()

