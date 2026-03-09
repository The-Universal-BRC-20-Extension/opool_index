"""
Message extraction service for OP_RETURN data.

Extracts and decodes OP_RETURN messages from Bitcoin transactions, assigning a sequential
op_return_number to each message since block 0. This sequential counter enables:

1. **Resume indexing**: Query MAX(op_return_number) from messages table to resume from
   the last processed OP_RETURN, even if block processing was interrupted.

2. **Reindexing**: Leverage the op_return_number count table to:
   - Detect gaps or inconsistencies in indexed data
   - Resume from a specific op_return_number checkpoint
   - Verify indexing completeness by comparing expected vs actual counts per block

3. **Consistency checks**: The sequential numbering allows validation that all OP_RETURNs
   from block 0 to current height are indexed without gaps.

The service supports:
- Protocol detection (Runestone, BRC-20 via JSON, Omni, Ordinals, etc.)
- Text decoding (UTF-8, ASCII, Latin-1)
- Address extraction (creator_address from vin[0], owner_address from vout)
- Parallel processing with atomic counter for op_return_number assignment
"""

import json
import re
from typing import Dict, Any, Optional, List, Tuple
from datetime import datetime, timezone
import structlog

from src.utils.bitcoin import is_op_return_script, extract_op_return_data
from src.models.message import Message
from src.models.bitcoin_rpc import BitcoinRPCService
from src.services.utxo_service import UTXOResolutionService


logger = structlog.get_logger()


class MessageExtractor:
    """
    Service for extracting and decoding OP_RETURN messages from Bitcoin transactions.
    """
    
    def __init__(self, db_session=None, bitcoin_rpc: Optional[BitcoinRPCService] = None, skip_creator_address: bool = False):
        self.logger = logger
        self.db = db_session
        self.bitcoin_rpc = bitcoin_rpc
        self.skip_creator_address = skip_creator_address
        # Increase cache size for better performance (10000 instead of 1000)
        cache_size = 10000 if not skip_creator_address else 0
        self.utxo_resolver = UTXOResolutionService(bitcoin_rpc, tx_cache_size=cache_size) if bitcoin_rpc and not skip_creator_address else None
    
    def extract_op_returns_from_block(
        self,
        block: Dict[str, Any],
        start_op_return_number: int = 0
    ) -> Tuple[List[Message], int]:
        """
        Extract all OP_RETURN messages from a block.
        
        Args:
            block: Block data from Bitcoin RPC
            start_op_return_number: Starting OP_RETURN number for sequential numbering
            
        Returns:
            Tuple of (list of Message objects, next_op_return_number)
        """
        messages = []
        op_return_number = start_op_return_number
        
        block_height = block.get("height", 0)
        block_hash = block.get("hash", "")
        block_timestamp = block.get("time", 0)
        block_dt = datetime.fromtimestamp(block_timestamp, tz=timezone.utc) if block_timestamp else datetime.now(timezone.utc)
        
        transactions = block.get("tx", [])
        
        self.logger.debug(
            "Extracting OP_RETURN from block",
            block_height=block_height,
            tx_count=len(transactions)
        )
        
        for tx_index, tx_item in enumerate(transactions):
            # Handle case where transaction is just a txid string
            if isinstance(tx_item, str):
                txid = tx_item
                if not self.bitcoin_rpc:
                    self.logger.warning(
                        "Transaction is txid string but no RPC service available",
                        txid=txid,
                        block_height=block_height
                    )
                    continue
                try:
                    tx_data = self.bitcoin_rpc.get_raw_transaction(txid, verbose=True)
                except Exception as e:
                    self.logger.warning(
                        "Failed to fetch transaction",
                        txid=txid,
                        error=str(e),
                        block_height=block_height
                    )
                    continue
            else:
                tx_data = tx_item
                txid = tx_data.get("txid", "")
            
            if not txid:
                continue
            
            tx_op_returns = self._extract_op_returns_from_transaction(
                tx_data=tx_data,
                block_height=block_height,
                block_hash=block_hash,
                block_timestamp=block_dt,
                tx_index=tx_index,
                start_op_return_number=op_return_number
            )
            
            messages.extend(tx_op_returns)
            op_return_number += len(tx_op_returns)
        
        self.logger.info(
            "OP_RETURN extraction completed",
            block_height=block_height,
            messages_found=len(messages),
            total_op_return_number=op_return_number
        )
        
        return messages, op_return_number
    
    def extract_op_returns_from_block_raw(
        self,
        block: Dict[str, Any]
    ) -> List[Message]:
        """
        Extract all OP_RETURN messages from a block WITHOUT assigning op_return_number.
        
        This is used for parallel processing where numbers are assigned later
        using an atomic counter.
        
        Args:
            block: Block data from Bitcoin RPC
            
        Returns:
            List of Message objects (with op_return_number=0, to be assigned later)
        """
        messages = []
        
        block_height = block.get("height", 0)
        block_hash = block.get("hash", "")
        block_timestamp = block.get("time", 0)
        block_dt = datetime.fromtimestamp(block_timestamp, tz=timezone.utc) if block_timestamp else datetime.now(timezone.utc)
        
        transactions = block.get("tx", [])
        
        for tx_index, tx_item in enumerate(transactions):
            # Handle case where transaction is just a txid string
            if isinstance(tx_item, str):
                txid = tx_item
                if not self.bitcoin_rpc:
                    self.logger.warning(
                        "Transaction is txid string but no RPC service available",
                        txid=txid,
                        block_height=block_height
                    )
                    continue
                try:
                    tx_data = self.bitcoin_rpc.get_raw_transaction(txid, verbose=True)
                except Exception as e:
                    self.logger.warning(
                        "Failed to fetch transaction",
                        txid=txid,
                        error=str(e),
                        block_height=block_height
                    )
                    continue
            else:
                tx_data = tx_item
                txid = tx_data.get("txid", "")
            
            if not txid:
                continue
            
            # Extract OP_RETURNs from this transaction (without numbering)
            tx_op_returns = self._extract_op_returns_from_transaction(
                tx_data=tx_data,
                block_height=block_height,
                block_hash=block_hash,
                block_timestamp=block_dt,
                tx_index=tx_index,
                start_op_return_number=0,
                assign_numbers=False
            )
            
            messages.extend(tx_op_returns)
        
        return messages
    
    def _extract_op_returns_from_transaction(
        self,
        tx_data: Dict[str, Any],
        block_height: int,
        block_hash: str,
        block_timestamp: datetime,
        tx_index: int,
        start_op_return_number: int,
        assign_numbers: bool = True
    ) -> List[Message]:
        """
        Extract all OP_RETURN outputs from a transaction.
        
        Args:
            tx_data: Transaction data from Bitcoin RPC
            block_height: Block height
            block_hash: Block hash
            block_timestamp: Block timestamp
            tx_index: Transaction index in block
            start_op_return_number: Starting OP_RETURN number for this transaction
            
        Returns:
            List of Message objects
        """
        messages = []
        txid = tx_data.get("txid", "")
        
        if not txid:
            return messages
        
        vouts = tx_data.get("vout", [])
        if not vouts:
            return messages
        
        op_return_count = 0
        
        for vout_index, vout in enumerate(vouts):
            if not isinstance(vout, dict):
                continue
            
            script_pub_key = vout.get("scriptPubKey", {})
            if not isinstance(script_pub_key, dict):
                continue
            
            # Fast filter: check if it's a nulldata (OP_RETURN) output
            if script_pub_key.get("type") != "nulldata":
                continue
            
            hex_script = script_pub_key.get("hex", "")
            if not hex_script:
                continue
            
            # Verify it's actually an OP_RETURN script
            if not is_op_return_script(hex_script):
                continue
            
            # Extract OP_RETURN data
            op_return_data_hex = extract_op_return_data(hex_script)
            if not op_return_data_hex:
                self.logger.debug(
                    "OP_RETURN script found but data extraction failed",
                    txid=txid,
                    vout_index=vout_index,
                    hex_script=hex_script[:100]
                )
                continue
            
            try:
                # Extract addresses: CREATOR_ADDRESS and OWNER_ADDRESS
                creator_address = None
                if not self.skip_creator_address and self.utxo_resolver:
                    creator_address = self._extract_creator_address(tx_data)
                owner_address = self._extract_owner_address(tx_data, vout_index)
                
                # Decode and analyze the message (ALWAYS create Message, even if not decodable)
                decoded_info = self._decode_and_analyze_message(op_return_data_hex)
                
                # Fast Runestone detection: check if script starts with OP_RETURN (6a) + OP_PUSHNUM_13 (5d)
                # This check is done AFTER data extraction to reuse existing protocol detection flow
                # Performance: single string comparison (2 bytes), negligible overhead
                is_runestone = False
                if len(hex_script) >= 4 and hex_script.startswith('6a5d'):
                    decoded_info["protocol"] = "runestone"
                    is_runestone = True
                    
                    # For Runestone: if OP_RETURN is not at vout[0], use vout[0] as owner_address
                    if vout_index != 0:
                        owner_address = self._extract_address_from_vout(tx_data, 0)
                
                # Clean NULL characters from text fields (PostgreSQL doesn't allow NUL in strings)
                decoded_text_clean = None
                if decoded_info["decoded_text"]:
                    # Replace NULL bytes with a placeholder or remove them
                    decoded_text_clean = decoded_info["decoded_text"].replace('\x00', '')
                    if not decoded_text_clean:  # If all characters were NULL, set to None
                        decoded_text_clean = None
                
                # ALWAYS create Message object, even if not decodable
                # is_human_readable=False indicates it's not decodable
                op_return_num = start_op_return_number + op_return_count if assign_numbers else 0
                message = Message(
                    op_return_number=op_return_num,
                    txid=txid,
                    vout_index=vout_index,
                    block_height=block_height,
                    block_hash=block_hash,
                    tx_index=tx_index,
                    timestamp=block_timestamp,
                    raw_data_hex=op_return_data_hex,  # Hex string doesn't contain NULL chars
                    data_size=decoded_info["data_size"],
                    decoded_text=decoded_text_clean,  # None if not decodable
                    is_human_readable=decoded_info["is_human_readable"],  # False if not decodable
                    mime_type=decoded_info["mime_type"],  # None if not detected
                    encoding=decoded_info["encoding"],  # None if not decodable
                    protocol=decoded_info["protocol"],  # Detected protocol (e.g., "omni")
                    creator_address=creator_address,  # Address from vin[0]
                    owner_address=owner_address  # Address from vout[op_return_index + 1], can be None
                )
                
                messages.append(message)
                op_return_count += 1
                
                # Only log if numbers are assigned (not in parallel mode)
                if assign_numbers:
                    self.logger.debug(
                        "OP_RETURN message created",
                        op_return_number=message.op_return_number,
                        txid=txid,
                        vout_index=vout_index,
                        is_human_readable=message.is_human_readable,
                        mime_type=message.mime_type,
                        protocol=message.protocol,
                        data_size=message.data_size,
                        creator_address=creator_address,
                        owner_address=owner_address
                    )
            except Exception as e:
                self.logger.error(
                    "Failed to create Message object",
                    txid=txid,
                    vout_index=vout_index,
                    error=str(e),
                    op_return_data_hex=op_return_data_hex[:100]
                )
                # Don't increment op_return_count if message creation failed
                continue
        
        return messages
    
    def _decode_and_analyze_message(self, hex_data: str) -> Dict[str, Any]:
        """
        Decode and analyze OP_RETURN message data.
        
        Args:
            hex_data: Hexadecimal string of OP_RETURN data
            
        Returns:
            Dict with decoded information:
            - data_size: Size in bytes
            - decoded_text: Decoded text if human-readable
            - is_human_readable: Whether text is human-readable
            - mime_type: Detected MIME type
            - encoding: Detected encoding
        """
        try:
            data_bytes = bytes.fromhex(hex_data)
            data_size = len(data_bytes)
        except ValueError:
            return {
                "data_size": 0,
                "decoded_text": None,
                "is_human_readable": False,
                "mime_type": None,
                "encoding": None,
                "protocol": None
            }
        
        # Detect protocol first (fallback for non-JSON data)
        protocol = self._detect_protocol(data_bytes)
        
        # Try to decode as UTF-8 text
        decoded_text, is_human_readable, encoding = self._try_decode_text(data_bytes)
        
        # If text is decodable, try to parse as JSON to extract protocol from "p" field
        # This is minimal: only parse JSON if text is already decodable (no overhead for binary data)
        if decoded_text and is_human_readable:
            json_protocol = self._extract_protocol_from_json(decoded_text)
            if json_protocol:
                protocol = json_protocol
        
        # Detect MIME type if not human-readable
        mime_type = None
        if not is_human_readable:
            mime_type = self._detect_mime_type(data_bytes)
        
        # IMPORTANT: Always return data, even if not decodable
        # The is_human_readable flag indicates if decoding was successful
        return {
            "data_size": data_size,
            "decoded_text": decoded_text,  # None if not decodable
            "is_human_readable": is_human_readable,  # False if not decodable
            "mime_type": mime_type,  # None if not detected
            "encoding": encoding,  # None if not decodable
            "protocol": protocol  # Detected protocol (e.g., "omni", "ord", "brc-20" from JSON)
        }
    
    def _try_decode_text(self, data_bytes: bytes) -> Tuple[Optional[str], bool, Optional[str]]:
        """
        Try to decode bytes as human-readable text.
        
        Args:
            data_bytes: Raw bytes to decode
            
        Returns:
            Tuple of (decoded_text, is_human_readable, encoding)
        """
        if not data_bytes:
            return None, False, None
        
        # Try UTF-8 first (most common)
        try:
            text = data_bytes.decode('utf-8', errors='replace')
            # Remove NULL characters (PostgreSQL doesn't allow them)
            text_clean = text.replace('\x00', '')
            # Check if readable (strict: no replacement chars, mostly printable)
            if text_clean and self._is_human_readable(text_clean):
                return text_clean, True, "UTF-8"
        except Exception:
            pass
        
        # Try ASCII
        try:
            text = data_bytes.decode('ascii')
            # Remove NULL characters
            text = text.replace('\x00', '')
            if text and self._is_human_readable(text):
                return text, True, "ASCII"
        except UnicodeDecodeError:
            pass
        
        # Try latin-1 (will always succeed, but check if readable)
        try:
            text = data_bytes.decode('latin-1')
            # Remove NULL characters
            text = text.replace('\x00', '')
            if text and self._is_human_readable(text):
                return text, True, "Latin-1"
        except Exception:
            pass
        
        return None, False, None
    
    def _detect_protocol(self, data_bytes: bytes) -> Optional[str]:
        """
        Detect protocol/asset type from data bytes.
        
        Args:
            data_bytes: Raw bytes to analyze
            
        Returns:
            Protocol name (e.g., "omni", "ord", "brc-20") or None
        """
        if not data_bytes:
            return None
        
        # Known protocol prefixes (case-insensitive)
        protocol_prefixes = {
            b'omni': 'omni',
            b'ord': 'ord',
            b'brc': 'brc-20',
            b'stamp': 'stamp',
            b'inscribe': 'inscribe',
            b'cntrprty': 'counterparty',
            b'docproof': 'docproof',
        }
        
        data_lower = data_bytes.lower()
        for prefix_bytes, protocol_name in protocol_prefixes.items():
            if data_lower.startswith(prefix_bytes):
                return protocol_name
        
        return None
    
    def _extract_protocol_from_json(self, decoded_text: str) -> Optional[str]:
        """
        Extract protocol from JSON field "p" if text is valid JSON.
        
        Minimal implementation: only parse JSON if text is already decodable.
        This avoids overhead for binary data while enabling protocol detection
        from JSON-encoded OP_RETURN messages (e.g., BRC-20).
        
        Args:
            decoded_text: Decoded text that might be JSON
            
        Returns:
            Protocol name from JSON["p"] if valid JSON with "p" field, None otherwise
        """
        if not decoded_text or not decoded_text.strip():
            return None
        
        try:
            json_data = json.loads(decoded_text)
            if isinstance(json_data, dict) and "p" in json_data:
                protocol = json_data["p"]
                if isinstance(protocol, str) and protocol.strip():
                    return protocol.strip()
        except (json.JSONDecodeError, TypeError, ValueError):
            # Not valid JSON or invalid structure - silently ignore
            pass
        
        return None
    
    def _is_human_readable(self, text: str) -> bool:
        """
        Check if text is human-readable.
        
        Args:
            text: Text to check (NULL bytes already removed)
            
        Returns:
            True if text is human-readable
        """
        if not text or len(text) == 0:
            return False
        
        # Check for replacement characters (�) - if present, not fully readable
        if '\ufffd' in text:
            return False
        
        # Check if majority of characters are printable or whitespace
        printable_count = sum(1 for c in text if c.isprintable() or c.isspace())
        printable_ratio = printable_count / len(text)
        
        # Require at least 80% printable characters
        if printable_ratio < 0.8:
            return False
        
        # Check for excessive control characters (except common ones like \n, \r, \t)
        control_chars = sum(1 for c in text if ord(c) < 32 and c not in '\n\r\t')
        if control_chars > len(text) * 0.1:  # More than 10% control chars
            return False
        
        # Check if it looks like valid text (not just random bytes)
        # Simple heuristic: check for common word patterns
        if len(text) > 10:
            # Check for common word separators or patterns
            has_word_patterns = bool(re.search(r'[a-zA-Z]{2,}', text))
            if has_word_patterns:
                return True
        
        # For short text, be more lenient
        if len(text) <= 10:
            return printable_ratio >= 0.9
        
        return True
    
    def _detect_mime_type(self, data_bytes: bytes) -> Optional[str]:
        """
        Detect MIME type from binary data.
        
        Args:
            data_bytes: Binary data to analyze
            
        Returns:
            MIME type string or None
        """
        if not data_bytes:
            return None
        
        # Try python-magic first (if available)
        try:
            import magic
            mime = magic.Magic(mime=True)
            detected = mime.from_buffer(data_bytes)
            if detected and detected != "application/octet-stream":
                return detected
        except ImportError:
            pass
        except Exception:
            pass
        
        # Fallback: Check magic bytes for common formats
        mime_type = self._detect_mime_by_magic_bytes(data_bytes)
        if mime_type:
            return mime_type
        
        # Try filetype library (if available)
        try:
            import filetype
            kind = filetype.guess(data_bytes)
            if kind:
                return kind.mime
        except ImportError:
            pass
        except Exception:
            pass
        
        return None
    
    def _extract_creator_address(self, tx_data: Dict[str, Any]) -> Optional[str]:
        """
        Extract CREATOR_ADDRESS from the first input (vin[0]).
        
        Args:
            tx_data: Transaction data from Bitcoin RPC
            
        Returns:
            Creator address or None if not found
        """
        if not self.utxo_resolver:
            return None
            
        try:
            vins = tx_data.get("vin", [])
            if not vins or len(vins) == 0:
                return None
            
            first_vin = vins[0]
            
            # Skip coinbase transactions (no previous txid)
            if "coinbase" in first_vin:
                return None
            
            prev_txid = first_vin.get("txid")
            prev_vout = first_vin.get("vout")
            
            if not prev_txid or prev_vout is None:
                return None
            
            # Get address from the previous transaction output
            creator_address = self.utxo_resolver.get_input_address(prev_txid, prev_vout)
            
            if not creator_address:
                self.logger.debug(
                    "Failed to extract creator address",
                    txid=tx_data.get("txid"),
                    prev_txid=prev_txid,
                    prev_vout=prev_vout
                )
            
            return creator_address
            
        except Exception as e:
            self.logger.warning(
                "Error extracting creator address",
                txid=tx_data.get("txid"),
                error=str(e)
            )
            return None
    
    def _extract_owner_address(self, tx_data: Dict[str, Any], op_return_vout_index: int) -> Optional[str]:
        """
        Extract OWNER_ADDRESS from the first output after OP_RETURN (vout[op_return_index + 1]).
        
        Args:
            tx_data: Transaction data from Bitcoin RPC
            op_return_vout_index: Index of the OP_RETURN output
            
        Returns:
            Owner address or None if not found or no output after OP_RETURN
        """
        try:
            vouts = tx_data.get("vout", [])
            if not vouts:
                return None
            
            # Get the output after OP_RETURN
            owner_vout_index = op_return_vout_index + 1
            
            if owner_vout_index >= len(vouts):
                # No output after OP_RETURN
                return None
            
            owner_vout = vouts[owner_vout_index]
            if not isinstance(owner_vout, dict):
                return None
            
            script_pub_key = owner_vout.get("scriptPubKey", {})
            if not isinstance(script_pub_key, dict):
                return None
            
            # Extract address from scriptPubKey
            # Try addresses field first (array)
            addresses = script_pub_key.get("addresses", [])
            if addresses and isinstance(addresses, list) and len(addresses) > 0:
                return addresses[0]
            
            # Try address field (string)
            address = script_pub_key.get("address")
            if address:
                return address
            
            # Try to extract from hex script
            script_hex = script_pub_key.get("hex")
            if script_hex:
                from src.utils.bitcoin import extract_address_from_script
                return extract_address_from_script(script_hex)
            
            return None
            
        except Exception as e:
            self.logger.warning(
                "Error extracting owner address",
                txid=tx_data.get("txid"),
                op_return_vout_index=op_return_vout_index,
                error=str(e)
            )
            return None
    
    def _extract_address_from_vout(self, tx_data: Dict[str, Any], vout_index: int) -> Optional[str]:
        """
        Extract address from a specific vout index.
        
        Args:
            tx_data: Transaction data from Bitcoin RPC
            vout_index: Index of the vout to extract address from
            
        Returns:
            Address or None if not found
        """
        try:
            vouts = tx_data.get("vout", [])
            if not vouts or vout_index >= len(vouts):
                return None
            
            vout = vouts[vout_index]
            if not isinstance(vout, dict):
                return None
            
            script_pub_key = vout.get("scriptPubKey", {})
            if not isinstance(script_pub_key, dict):
                return None
            
            # Extract address from scriptPubKey
            # Try addresses field first (array)
            addresses = script_pub_key.get("addresses", [])
            if addresses and isinstance(addresses, list) and len(addresses) > 0:
                return addresses[0]
            
            # Try address field (string)
            address = script_pub_key.get("address")
            if address:
                return address
            
            # Try to extract from hex script
            script_hex = script_pub_key.get("hex")
            if script_hex:
                from src.utils.bitcoin import extract_address_from_script
                return extract_address_from_script(script_hex)
            
            return None
            
        except Exception as e:
            self.logger.warning(
                "Error extracting address from vout",
                txid=tx_data.get("txid"),
                vout_index=vout_index,
                error=str(e)
            )
            return None
    
    def _detect_mime_by_magic_bytes(self, data_bytes: bytes) -> Optional[str]:
        """
        Detect MIME type by checking magic bytes.
        
        Args:
            data_bytes: Binary data
            
        Returns:
            MIME type or None
        """
        if not data_bytes:
            return None
        
        # JSON (starts with { or [)
        if data_bytes.startswith(b'{') or data_bytes.startswith(b'['):
            try:
                import json
                json.loads(data_bytes.decode('utf-8', errors='ignore'))
                return "application/json"
            except Exception:
                pass
        
        # PNG
        if data_bytes.startswith(b'\x89PNG\r\n\x1a\n'):
            return "image/png"
        
        # JPEG
        if data_bytes.startswith(b'\xff\xd8\xff'):
            return "image/jpeg"
        
        # GIF
        if data_bytes.startswith(b'GIF87a') or data_bytes.startswith(b'GIF89a'):
            return "image/gif"
        
        # PDF
        if data_bytes.startswith(b'%PDF'):
            return "application/pdf"
        
        # ZIP (including many formats like .docx, .xlsx)
        if data_bytes.startswith(b'PK\x03\x04'):
            return "application/zip"
        
        # XML
        if data_bytes.startswith(b'<?xml'):
            return "application/xml"
        
        # HTML
        if data_bytes.startswith(b'<html') or data_bytes.startswith(b'<!DOCTYPE html'):
            return "text/html"
        
        return None

