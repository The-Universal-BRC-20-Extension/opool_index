from collections import OrderedDict
from typing import Dict, Any, Optional

import structlog

from ..models.bitcoin_rpc import BitcoinRPCService
from ..utils.bitcoin import extract_address_from_script

logger = structlog.get_logger()


class UTXOResolutionService:
    """Service for resolving transaction inputs to their source addresses."""

    def __init__(self, bitcoin_rpc: BitcoinRPCService, tx_cache_size: int = 1000):
        self.rpc = bitcoin_rpc
        self.tx_cache: OrderedDict[str, Dict[str, Any]] = OrderedDict()
        self.tx_cache_size = tx_cache_size

    def get_input_address(self, txid: str, vout: int) -> Optional[str]:
        """Get the address that controls a specific UTXO."""
        tx_data = self._get_transaction(txid)
        if not tx_data or "vout" not in tx_data:
            return None

        if vout >= len(tx_data["vout"]):
            return None

        output = tx_data["vout"][vout]
        script_pub_key = output.get("scriptPubKey", {})

        addresses = script_pub_key.get("addresses") or script_pub_key.get("address")
        if addresses:
            if isinstance(addresses, list) and addresses:
                return addresses[0]
            elif isinstance(addresses, str):
                return addresses

        script_hex = script_pub_key.get("hex")
        if script_hex:
            return extract_address_from_script(script_hex)

        return None

    def _get_transaction(self, txid: str) -> Optional[Dict[str, Any]]:
        """Get transaction data with LRU caching."""
        if txid in self.tx_cache:
            self.tx_cache.move_to_end(txid)
            return self.tx_cache[txid]

        try:
            tx_data = self.rpc.get_raw_transaction(txid)
            if tx_data is None:
                return None

            self.tx_cache[txid] = tx_data
            if len(self.tx_cache) > self.tx_cache_size:
                self.tx_cache.popitem(last=False)

            return tx_data
        except Exception as e:
            logger.error("Failed to get transaction", txid=txid, error=str(e))
            return None
