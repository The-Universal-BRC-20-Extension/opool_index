from pydantic import model_validator
from pydantic_settings import BaseSettings
from typing import Optional


class Settings(BaseSettings):
    # Database
    DB_USER: str = "user"
    DB_PASSWORD: str = "password"
    DB_HOST: str = "localhost"
    DB_PORT: int = 5432
    DB_NAME: str = "extract_messages"
    DATABASE_URL: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def assemble_db_connection(cls, values):
        if values.get("DATABASE_URL"):
            return values
        values["DATABASE_URL"] = (
            f"postgresql+psycopg2://{values.get('DB_USER', 'user')}:{values.get('DB_PASSWORD', 'password')}@"
            f"{values.get('DB_HOST', 'localhost')}:{values.get('DB_PORT', 5432)}/{values.get('DB_NAME', 'extract_messages')}"
        )
        return values

    # Bitcoin RPC
    BITCOIN_RPC_URL: str = "http://localhost:8332"
    BITCOIN_RPC_USER: Optional[str] = None  # Optional if using cookie
    BITCOIN_RPC_PASSWORD: Optional[str] = None  # Optional if using cookie
    BITCOIN_RPC_COOKIE_FILE: Optional[str] = "/var/lib/bitcoin/.bitcoin/.cookie"  # Cookie file path
    BITCOIN_RPC_TIMEOUT: int = 60  # HTTP timeout in seconds (default: 60s, AuthServiceProxy default: 30s)
    BITCOIN_RPC_RECONNECT_AFTER_CALLS: int = 0  # Force reconnection after N calls (0 = disabled, default: disabled to avoid race conditions)
    BITCOIN_RPC_RECONNECT_AFTER_SECONDS: int = 600  # Force reconnection after N seconds of inactivity (default: 600s = 10min, 0 = disabled)

    # Indexing settings
    START_BLOCK_HEIGHT: int = 0  # Generic default; users set their own start height
    BATCH_SIZE: int = 1000
    MAX_REORG_DEPTH: int = 100

    # Performance
    MAX_WORKERS: int = 1  # Sequential processing
    DB_POOL_SIZE: int = 5
    QUERY_TIMEOUT: int = 30

    # Monitoring
    LOG_LEVEL: str = "INFO"
    METRICS_ENABLED: bool = True
    HEALTH_CHECK_INTERVAL: int = 60

    # Logging to files
    LOG_DIR: str = "/var/log/extract-messages"
    LOG_FILE: Optional[str] = None  # Auto: {LOG_DIR}/extract-messages.log
    LOG_FILE_MAX_BYTES: int = 10485760  # 10MB
    LOG_FILE_BACKUP_COUNT: int = 5  # Keep 5 backup files
    LOG_TO_STDOUT: bool = True  # Also log to stdout for journalctl

    # Error handling
    MAX_RETRIES: int = 3
    RETRY_DELAY: int = 5
    STOP_ON_ERROR: bool = False  # Only stop on critical errors, not validation errors

    class Config:
        env_file = ".env"
        extra = "ignore"


settings = Settings()
