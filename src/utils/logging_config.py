"""
Logging configuration for extract messages daemon.

Provides structured logging to both files and stdout.
"""

import logging
import sys
from pathlib import Path
from logging.handlers import RotatingFileHandler
from typing import Optional

import structlog

from src.config import settings


def setup_logging(
    log_level: Optional[str] = None,
    log_file: Optional[str] = None,
    log_to_stdout: bool = True
):
    """
    Setup structured logging with file and stdout handlers.

    Args:
        log_level: Log level (default: from settings)
        log_file: Log file path (default: from settings)
        log_to_stdout: Also log to stdout (default: True)
    """
    log_level = log_level or settings.LOG_LEVEL.upper()
    log_file = log_file or settings.LOG_FILE

    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)

    handlers = []

    if log_file:
        file_handler = RotatingFileHandler(
            filename=log_file,
            maxBytes=settings.LOG_FILE_MAX_BYTES,
            backupCount=settings.LOG_FILE_BACKUP_COUNT,
            encoding='utf-8'
        )
        file_handler.setLevel(getattr(logging, log_level))
        handlers.append(file_handler)

    if log_to_stdout:
        stdout_handler = logging.StreamHandler(sys.stdout)
        stdout_handler.setLevel(getattr(logging, log_level))
        handlers.append(stdout_handler)

    logging.basicConfig(
        level=getattr(logging, log_level),
        format="%(message)s",
        handlers=handlers
    )

    base_processors = [
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.add_log_level,
        structlog.processors.StackInfoRenderer(),
    ]

    if log_file:
        renderer = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer()

    structlog.configure(
        processors=base_processors + [renderer],
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, log_level)
        ),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_log_file_path() -> Optional[Path]:
    """Get the current log file path."""
    log_file = settings.LOG_FILE
    if not log_file:
        if settings.LOG_DIR:
            log_file = str(Path(settings.LOG_DIR) / "extract-messages.log")
        else:
            return None
    return Path(log_file)
