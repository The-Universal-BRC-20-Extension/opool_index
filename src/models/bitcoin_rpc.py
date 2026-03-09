"""
Bitcoin RPC service for blockchain interaction.
"""

import time
import random
import os
import threading
from pathlib import Path
from typing import Dict, Any, List, Optional
from bitcoinrpc.authproxy import AuthServiceProxy, JSONRPCException
from src.config import settings
import structlog
from functools import wraps
from enum import Enum

logger = structlog.get_logger()


class ConnectionState(Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    FAILED = "failed"


def retry_on_rpc_error(max_retries: int = 3, base_delay: float = 1.0, max_delay: float = 60.0):
    """
    Decorator for automatic retry with exponential backoff on RPC errors.

    Args:
        max_retries: Maximum number of retry attempts
        base_delay: Base delay in seconds between retries
        max_delay: Maximum delay in seconds between retries
    """

    def decorator(func):
        @wraps(func)
        def wrapper(self, *args, **kwargs):
            last_exception = None

            for attempt in range(max_retries + 1):
                try:
                    return func(self, *args, **kwargs)
                except (ConnectionError, JSONRPCException, Exception) as e:
                    last_exception = e

                    if self._is_connection_error(e):
                        logger.warning(
                            "RPC connection error detected, forcing reconnection",
                            error=str(e),
                            attempt=attempt + 1,
                            max_retries=max_retries,
                        )
                        self._force_reconnect()
                        self._connection_state = ConnectionState.DEGRADED

                    if attempt == max_retries:
                        logger.error(
                            "RPC call failed after all retries",
                            function=func.__name__,
                            error=str(e),
                            attempts=attempt + 1,
                        )
                        break

                    delay = min(base_delay * (2**attempt), max_delay)
                    jitter = random.uniform(0, delay * 0.1)  # nosec B311
                    actual_delay = delay + jitter

                    logger.info(
                        "RPC call failed, retrying",
                        function=func.__name__,
                        error=str(e),
                        attempt=attempt + 1,
                        max_retries=max_retries,
                        retry_delay=actual_delay,
                    )

                    time.sleep(actual_delay)

            self._connection_state = ConnectionState.FAILED
            raise last_exception

        return wrapper

    return decorator


class BitcoinRPCService:
    """
    Enhanced Bitcoin RPC service with robust error handling, automatic retry,
    and connection management to prevent "Request-sent" errors.
    """

    def __init__(
        self,
        rpc_url: Optional[str] = None,
        rpc_user: Optional[str] = None,
        rpc_password: Optional[str] = None,
        cookie_file: Optional[str] = None
    ):
        """
        Initialize Bitcoin RPC service with enhanced error handling.
        Supports both cookie-based and user/password authentication.

        Args:
            rpc_url: RPC URL (default from settings)
            rpc_user: RPC username (default from settings, optional if using cookie)
            rpc_password: RPC password (default from settings, optional if using cookie)
            cookie_file: Path to Bitcoin RPC cookie file (default from settings)
        """
        self.rpc_url = rpc_url or settings.BITCOIN_RPC_URL
        self.cookie_file = cookie_file or settings.BITCOIN_RPC_COOKIE_FILE
        self.rpc_user = rpc_user or settings.BITCOIN_RPC_USER
        self.rpc_password = rpc_password or settings.BITCOIN_RPC_PASSWORD

        if not self.rpc_url:
            raise ValueError("Bitcoin RPC URL is required")

        # Determine authentication method: cookie takes precedence
        self.use_cookie = False
        if self.cookie_file:
            cookie_path = Path(self.cookie_file)
            if cookie_path.exists() and cookie_path.is_file():
                self.use_cookie = True
                logger.info(
                    "Using cookie-based authentication",
                    cookie_file=str(cookie_path)
                )
            else:
                logger.warning(
                    "Cookie file specified but not found, falling back to user/password",
                    cookie_file=str(cookie_path)
                )

        # Fallback to user/password if cookie not available
        if not self.use_cookie:
            if not self.rpc_user:
                raise ValueError(
                    "Bitcoin RPC username is required when not using cookie authentication"
                )
            if not self.rpc_password:
                raise ValueError(
                    "Bitcoin RPC password is required when not using cookie authentication"
                )

            if self.rpc_password == "your_rpc_password_here":  # nosec B105
                raise ValueError(
                    "Bitcoin RPC password is set to placeholder value. "
                    "For rpcauth setup, use the actual password (not the hash). "
                    "Example: if your bitcoin.conf has 'rpcauth=bitcoinrpc:hash$salt', "
                    "use the original password that generated this hash."
                )

            # Build connection URL for user/password authentication
            if self.rpc_url.startswith("http"):
                if "@" in self.rpc_url:
                    self.connection_url = self.rpc_url
                else:
                    protocol, rest = self.rpc_url.split("://", 1)
                    self.connection_url = f"{protocol}://{self.rpc_user}:{self.rpc_password}@{rest}"
            else:
                self.connection_url = f"http://{self.rpc_user}:{self.rpc_password}@{self.rpc_url}"

        # For cookie authentication, use base URL without credentials
        else:
            # Extract base URL without credentials
            if self.rpc_url.startswith("http"):
                if "@" in self.rpc_url:
                    # Remove credentials from URL
                    protocol, rest = self.rpc_url.split("://", 1)
                    if "@" in rest:
                        _, url_part = rest.split("@", 1)
                        self.connection_url = f"{protocol}://{url_part}"
                    else:
                        self.connection_url = self.rpc_url
                else:
                    self.connection_url = self.rpc_url
            else:
                self.connection_url = f"http://{self.rpc_url}"

        self._rpc = None
        self._connection_state = ConnectionState.HEALTHY
        self._last_health_check = 0
        self._health_check_interval = 30
        self._consecutive_failures = 0
        self._max_consecutive_failures = 5
        
        # Connection management for periodic reconnection
        self._rpc_timeout = settings.BITCOIN_RPC_TIMEOUT
        self._reconnect_after_calls = settings.BITCOIN_RPC_RECONNECT_AFTER_CALLS
        self._reconnect_after_seconds = settings.BITCOIN_RPC_RECONNECT_AFTER_SECONDS
        self._call_count = 0
        self._connection_created_at = 0
        self._last_used_at = 0
        
        # Thread safety: prevent concurrent reconnections
        self._connection_lock = threading.Lock()

        logger.info(
            "Bitcoin RPC service initialized",
            rpc_url=self.rpc_url,
            auth_method="cookie" if self.use_cookie else "user/password",
            connection_state=self._connection_state.value,
        )

    def _is_connection_error(self, error: Exception) -> bool:
        """Check if an error is connection-related and should trigger reconnection."""
        error_str = str(error).lower()
        connection_error_indicators = [
            "request-sent",
            "connection refused",
            "connection reset",
            "connection aborted",
            "timeout",
            "socket error",
            "cannotsendrequest",
            "connection closed",
            "remote end closed",
            "broken pipe",
        ]
        return any(indicator in error_str for indicator in connection_error_indicators)

    def _force_reconnect(self):
        """Force reconnection by closing existing connection. Thread-safe."""
        with self._connection_lock:
            if self._rpc is not None:
                try:
                    self._rpc = None
                    self._call_count = 0
                    self._connection_created_at = 0
                    self._last_used_at = 0
                    logger.info("Forced RPC reconnection")
                except Exception as e:
                    logger.warning("Error during forced reconnection", error=str(e))

    def _health_check(self) -> bool:
        """
        Perform health check on RPC connection.

        Returns:
            bool: True if connection is healthy
        """
        current_time = time.time()

        if current_time - self._last_health_check < self._health_check_interval:
            return self._connection_state == ConnectionState.HEALTHY

        try:
            rpc = self._get_rpc_connection()
            rpc.getblockcount()

            self._connection_state = ConnectionState.HEALTHY
            self._consecutive_failures = 0
            self._last_health_check = current_time

            logger.debug("RPC health check passed")
            return True

        except Exception as e:
            self._consecutive_failures += 1

            if self._consecutive_failures >= self._max_consecutive_failures:
                self._connection_state = ConnectionState.FAILED
                logger.error(
                    "RPC health check failed, connection marked as failed",
                    error=str(e),
                    consecutive_failures=self._consecutive_failures,
                )
            else:
                self._connection_state = ConnectionState.DEGRADED
                logger.warning(
                    "RPC health check failed, connection degraded",
                    error=str(e),
                    consecutive_failures=self._consecutive_failures,
                )

            self._last_health_check = current_time
            return False

    def _should_reconnect_periodically(self) -> bool:
        """
        Check if periodic reconnection is needed based on call count or time.

        Returns:
            bool: True if reconnection is needed
        """
        if self._rpc is None:
            return False
        
        current_time = time.time()
        
        # Check if reconnection is needed based on call count
        if self._reconnect_after_calls > 0 and self._call_count >= self._reconnect_after_calls:
            logger.info(
                "Periodic reconnection triggered by call count",
                call_count=self._call_count,
                threshold=self._reconnect_after_calls
            )
            return True
        
        # Check if reconnection is needed based on inactivity time
        if self._reconnect_after_seconds > 0 and self._last_used_at > 0:
            inactivity_time = current_time - self._last_used_at
            if inactivity_time >= self._reconnect_after_seconds:
                logger.info(
                    "Periodic reconnection triggered by inactivity",
                    inactivity_seconds=inactivity_time,
                    threshold=self._reconnect_after_seconds
                )
                return True
        
        return False

    def _get_rpc_connection(self) -> AuthServiceProxy:
        """
        Get or create RPC connection with health checking, timeout, and periodic reconnection.
        Thread-safe to prevent concurrent reconnections.

        Returns:
            AuthServiceProxy: RPC connection

        Raises:
            ConnectionError: If connection fails
        """
        # Use lock to prevent concurrent reconnections
        with self._connection_lock:
            if self._connection_state == ConnectionState.FAILED:
                self._force_reconnect()

            # Check if periodic reconnection is needed (only if connection exists)
            if self._rpc is not None and self._should_reconnect_periodically():
                self._force_reconnect()

            if self._rpc is None:
                try:
                    logger.info("Creating new RPC connection")
                    
                    # Use cookie authentication if available, otherwise use user/password
                    if self.use_cookie:
                        cookie_path = Path(self.cookie_file)
                        if not cookie_path.exists():
                            raise ConnectionError(
                                f"Cookie file not found: {cookie_path}. "
                                "Ensure Bitcoin Core is running and the cookie file exists."
                            )
                        
                        # Read cookie file: format is "username:password"
                        try:
                            with open(cookie_path, 'r', encoding='utf-8') as f:
                                cookie_content = f.read().strip()
                            
                            if ':' not in cookie_content:
                                raise ValueError("Invalid cookie file format: expected 'username:password'")
                            
                            cookie_user, cookie_password = cookie_content.split(':', 1)
                            
                            # Build connection URL with cookie credentials
                            if self.connection_url.startswith("http"):
                                protocol, rest = self.connection_url.split("://", 1)
                                if "@" in rest:
                                    # Remove existing credentials if any
                                    _, url_part = rest.split("@", 1)
                                else:
                                    url_part = rest
                                connection_url_with_auth = f"{protocol}://{cookie_user}:{cookie_password}@{url_part}"
                            else:
                                connection_url_with_auth = f"http://{cookie_user}:{cookie_password}@{self.connection_url}"
                            
                            logger.debug("Using cookie-based authentication", cookie_file=str(cookie_path))
                            self._rpc = AuthServiceProxy(connection_url_with_auth, timeout=self._rpc_timeout)
                            
                        except IOError as e:
                            raise ConnectionError(
                                f"Failed to read cookie file {cookie_path}: {e}. "
                                "Check file permissions (usually 600) and ensure the user has read access."
                            )
                        except ValueError as e:
                            raise ConnectionError(f"Invalid cookie file format: {e}")
                    else:
                        # Use user/password authentication
                        self._rpc = AuthServiceProxy(self.connection_url, timeout=self._rpc_timeout)
                    
                    self._connection_state = ConnectionState.HEALTHY
                    self._connection_created_at = time.time()
                    self._call_count = 0
                    self._last_used_at = time.time()

                    self._rpc.getblockcount()

                    logger.info(
                        "RPC connection established successfully",
                        timeout=self._rpc_timeout,
                        reconnect_after_calls=self._reconnect_after_calls,
                        reconnect_after_seconds=self._reconnect_after_seconds
                    )

                except Exception as e:
                    self._connection_state = ConnectionState.FAILED
                    error_msg = str(e).lower()

                    if "401" in error_msg or "unauthorized" in error_msg:
                        if self.use_cookie:
                            auth_error_msg = (
                                f"Bitcoin RPC authentication failed: {e}\n"
                                f"Cookie file: {self.cookie_file}\n"
                                "Check that:\n"
                                "1. Bitcoin Core is running\n"
                                "2. Cookie file exists and is readable\n"
                                "3. Cookie file permissions are correct (usually 600)\n"
                                "4. The user running this service has access to the cookie file"
                            )
                        else:
                            auth_error_msg = (
                                f"Bitcoin RPC authentication failed: {e}\n"
                                "For rpcauth setup:\n"
                                "1. Check your bitcoin.conf has: rpcauth=bitcoinrpc:hash$salt\n"
                                "2. Use the ORIGINAL password (not the hash) in BITCOIN_RPC_PASSWORD\n"
                                "3. Ensure rpcallowip=127.0.0.1 is set\n"
                                "4. Restart Bitcoin Core after config changes\n"
                                "Alternatively, use cookie authentication by setting BITCOIN_RPC_COOKIE_FILE"
                            )
                        logger.error("RPC authentication error", error=auth_error_msg)
                        raise ConnectionError(auth_error_msg)
                    elif "connection refused" in error_msg:
                        conn_error_msg = (
                            f"Bitcoin RPC connection refused: {e}\n"
                            "Check that:\n"
                            "1. Bitcoin Core is running\n"
                            "2. RPC server is enabled (server=1 in bitcoin.conf)\n"
                            f"3. RPC port {self.rpc_url} is accessible"
                        )
                        logger.error("RPC connection refused", error=conn_error_msg)
                        raise ConnectionError(conn_error_msg)
                    else:
                        logger.error("Failed to create RPC connection", error=str(e))
                        raise ConnectionError(f"Failed to connect to Bitcoin RPC: {e}")

            # Update usage tracking (inside lock to ensure consistency)
            self._call_count += 1
            self._last_used_at = time.time()
            
            return self._rpc

    def get_connection_status(self) -> Dict[str, Any]:
        """
        Get current connection status information.

        Returns:
            Dict with connection status details
        """
        return {
            "state": self._connection_state.value,
            "consecutive_failures": self._consecutive_failures,
            "last_health_check": self._last_health_check,
            "connection_url": self.rpc_url,
            "auth_method": "cookie" if self.use_cookie else "user/password",
            "cookie_file": str(self.cookie_file) if self.use_cookie else None,
            "healthy": self._connection_state == ConnectionState.HEALTHY,
            "rpc_timeout": self._rpc_timeout,
            "call_count": self._call_count,
            "reconnect_after_calls": self._reconnect_after_calls,
            "reconnect_after_seconds": self._reconnect_after_seconds,
            "last_used_at": self._last_used_at,
        }

    @retry_on_rpc_error(max_retries=3, base_delay=1.0, max_delay=30.0)
    def get_best_block_hash(self) -> str:
        """
        Get the best block hash with automatic retry.

        Returns:
            str: Best block hash

        Raises:
            ConnectionError: If RPC connection fails after retries
            JSONRPCException: If RPC call fails after retries
        """
        try:
            rpc = self._get_rpc_connection()
            return rpc.getbestblockhash()
        except JSONRPCException as e:
            raise JSONRPCException(f"Failed to get best block hash: {e}")

    @retry_on_rpc_error(max_retries=3, base_delay=1.0, max_delay=30.0)
    def get_block_count(self) -> int:
        """
        Get current block count with automatic retry.
        The retry mechanism handles connection errors, no need for aggressive health checks.

        Returns:
            int: Current block count

        Raises:
            ConnectionError: If RPC connection fails after retries
            JSONRPCException: If RPC call fails after retries
        """
        try:
            rpc = self._get_rpc_connection()
            return rpc.getblockcount()
        except JSONRPCException as e:
            raise JSONRPCException(f"Failed to get block count: {e}")

    @retry_on_rpc_error(max_retries=3, base_delay=1.0, max_delay=30.0)
    def get_block(self, block_hash: str, verbosity: int = 2) -> Dict[str, Any]:
        """
        Get block by hash with automatic retry.

        Args:
            block_hash: Block hash to retrieve
            verbosity: 0=hex, 1=basic info, 2=full transaction data

        Returns:
            Dict[str, Any]: Block data

        Raises:
            ConnectionError: If RPC connection fails after retries
            JSONRPCException: If RPC call fails after retries
        """
        try:
            rpc = self._get_rpc_connection()
            block = rpc.getblock(block_hash, verbosity)
            transactions = block.get("tx", [])
            if transactions and not isinstance(transactions[0], dict):
                logger.error("Block transactions are not dicts! Example: %s", transactions[0])
            return block
        except JSONRPCException as e:
            raise JSONRPCException(f"Failed to get block {block_hash}: {e}")

    @retry_on_rpc_error(max_retries=3, base_delay=1.0, max_delay=30.0)
    def get_block_by_height(self, height: int, verbosity: int = 2) -> Dict[str, Any]:
        """
        Get block by height with automatic retry.

        Args:
            height: Block height to retrieve
            verbosity: 0=hex, 1=basic info, 2=full transaction data

        Returns:
            Dict[str, Any]: Block data

        Raises:
            ConnectionError: If RPC connection fails after retries
            JSONRPCException: If RPC call fails after retries
        """
        try:
            rpc = self._get_rpc_connection()
            block_hash = rpc.getblockhash(height)
            return self.get_block(block_hash, verbosity)
        except JSONRPCException as e:
            raise JSONRPCException(f"Failed to get block at height {height}: {e}")

    @retry_on_rpc_error(max_retries=3, base_delay=1.0, max_delay=30.0)
    def get_raw_transaction(self, txid: str, verbose: bool = True) -> Dict[str, Any]:
        """
        Get transaction by ID with automatic retry.

        Args:
            txid: Transaction ID
            verbose: If True, return decoded transaction; if False, return hex

        Returns:
            Dict[str, Any]: Transaction data

        Raises:
            ConnectionError: If RPC connection fails after retries
            JSONRPCException: If RPC call fails after retries
        """
        try:
            rpc = self._get_rpc_connection()
            return rpc.getrawtransaction(txid, verbose)
        except JSONRPCException as e:
            raise JSONRPCException(f"Failed to get transaction {txid}: {e}")

    @retry_on_rpc_error(max_retries=3, base_delay=1.0, max_delay=30.0)
    def decode_raw_transaction(self, hex_tx: str) -> Dict[str, Any]:
        """
        Decode hex transaction with automatic retry.

        Args:
            hex_tx: Hex-encoded transaction

        Returns:
            Dict[str, Any]: Decoded transaction data

        Raises:
            ConnectionError: If RPC connection fails after retries
            JSONRPCException: If RPC call fails after retries
        """
        try:
            rpc = self._get_rpc_connection()
            return rpc.decoderawtransaction(hex_tx)
        except JSONRPCException as e:
            raise JSONRPCException(f"Failed to decode transaction: {e}")

    @retry_on_rpc_error(max_retries=3, base_delay=1.0, max_delay=30.0)
    def get_block_hash(self, height: int) -> str:
        """
        Get block hash by height with automatic retry.

        Args:
            height: Block height

        Returns:
            str: Block hash

        Raises:
            ConnectionError: If RPC connection fails after retries
            JSONRPCException: If RPC call fails after retries
        """
        try:
            rpc = self._get_rpc_connection()
            return rpc.getblockhash(height)
        except JSONRPCException as e:
            raise JSONRPCException(f"Failed to get block hash for height {height}: {e}")

    @retry_on_rpc_error(max_retries=3, base_delay=1.0, max_delay=30.0)
    def get_blockchain_info(self) -> Dict[str, Any]:
        """
        Get blockchain information with automatic retry.

        Returns:
            Dict[str, Any]: Blockchain info including chain, blocks, headers, etc.

        Raises:
            ConnectionError: If RPC connection fails after retries
            JSONRPCException: If RPC call fails after retries
        """
        try:
            rpc = self._get_rpc_connection()
            return rpc.getblockchaininfo()
        except JSONRPCException as e:
            raise JSONRPCException(f"Failed to get blockchain info: {e}")

    @retry_on_rpc_error(max_retries=3, base_delay=1.0, max_delay=30.0)
    def get_raw_mempool(self) -> List[str]:
        """
        Get raw mempool transaction IDs with automatic retry.

        Returns:
            List[str]: List of transaction IDs in mempool

        Raises:
            ConnectionError: If RPC connection fails after retries
            JSONRPCException: If RPC call fails after retries
        """
        try:
            rpc = self._get_rpc_connection()
            return rpc.getrawmempool()
        except JSONRPCException as e:
            raise JSONRPCException(f"Failed to get raw mempool: {e}")

    def test_connection(self) -> bool:
        """
        Test RPC connection with health check.

        Returns:
            bool: True if connection successful
        """
        try:
            return self._health_check()
        except Exception:
            return False

    @retry_on_rpc_error(max_retries=3, base_delay=1.0, max_delay=30.0)
    def get_network_info(self) -> Dict[str, Any]:
        """
        Get network information with automatic retry.

        Returns:
            Dict[str, Any]: Network info

        Raises:
            ConnectionError: If RPC connection fails after retries
            JSONRPCException: If RPC call fails after retries
        """
        try:
            rpc = self._get_rpc_connection()
            return rpc.getnetworkinfo()
        except JSONRPCException as e:
            raise JSONRPCException(f"Failed to get network info: {e}")

    def is_mainnet(self) -> bool:
        """
        Check if connected to mainnet with automatic retry.

        Returns:
            bool: True if mainnet, False if testnet/regtest
        """
        try:
            blockchain_info = self.get_blockchain_info()
            return blockchain_info.get("chain") == "main"
        except Exception:
            return False

    def close(self):
        """Close RPC connection and reset state."""
        if self._rpc is not None:
            try:
                self._rpc = None
                self._connection_state = ConnectionState.HEALTHY
                self._consecutive_failures = 0
                logger.info("RPC connection closed")
            except Exception as e:
                logger.warning("Error during RPC connection close", error=str(e))

    def reset_connection(self):
        """
        Completely reset RPC connection state.

        This method is useful for startup scenarios where previous connection
        state might be corrupted or stale.
        """
        try:
            self._rpc = None

            self._connection_state = ConnectionState.HEALTHY
            self._consecutive_failures = 0
            self._last_health_check = 0

            logger.info(
                "RPC connection reset completed",
                rpc_url=self.rpc_url,
            )

            test_result = self.test_connection()
            if not test_result:
                logger.error("RPC connection test failed after reset")
                raise ConnectionError("RPC connection test failed after reset")

            logger.info("RPC connection reset and test successful")

        except Exception as e:
            logger.error("Error during RPC connection reset", error=str(e))
            raise e
