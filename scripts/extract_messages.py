#!/usr/bin/env python3
"""
Script to extract OP_RETURN messages from the Bitcoin blockchain.

This script iterates over all Bitcoin blocks from block 0 (or a starting block)
and extracts all OP_RETURN outputs for storage in the messages table.
"""

import argparse
import sys
import time
import threading
import logging
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any, Tuple
from concurrent.futures import ThreadPoolExecutor, as_completed

import structlog
from sqlalchemy.orm import Session
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import IntegrityError

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.config import settings
from src.models.bitcoin_rpc import BitcoinRPCService
from src.services.message_extractor import MessageExtractor
from src.models.message import Message
from src.models.processed_block import ProcessedBlock
from src.database.connection import SessionLocal


logger = structlog.get_logger()


class AtomicCounter:
    """
    Thread-safe atomic counter for op_return_number.
    
    Ensures each OP_RETURN receives a unique sequential number
    even when processing multiple blocks in parallel.
    """
    
    def __init__(self, initial_value: int = 0):
        """
        Initialize atomic counter.
        
        Args:
            initial_value: Starting value for the counter
        """
        self._value = initial_value
        self._lock = threading.Lock()
    
    def reserve_range(self, count: int) -> int:
        """
        Reserve a range of numbers atomically.
        
        Args:
            count: Number of consecutive numbers to reserve
            
        Returns:
            Starting number of the reserved range
        """
        with self._lock:
            start = self._value
            self._value += count
            return start
    
    def get(self) -> int:
        """Get current counter value."""
        with self._lock:
            return self._value


class MessageExtractionService:
    """
    Main service for OP_RETURN message extraction.
    """
    
    def __init__(self, db_session: Session, bitcoin_rpc: BitcoinRPCService, skip_creator_address: bool = False):
        self.db = db_session
        self.rpc = bitcoin_rpc
        self.skip_creator_address = skip_creator_address
        self.extractor = MessageExtractor(bitcoin_rpc=bitcoin_rpc, skip_creator_address=skip_creator_address)
        self.logger = logger
        
        # State for sequential numbering
        self.current_op_return_number = 0
        self.checkpoint_file = Path("extract_messages_checkpoint.txt")
        
        # Batch buffer for processed_blocks
        self.processed_blocks_buffer = []
    
    def load_checkpoint(self) -> int:
        """
        Load the last processed OP_RETURN number from checkpoint file.
        
        Returns:
            Last op_return_number processed, or 0 if no checkpoint
        """
        if self.checkpoint_file.exists():
            try:
                with open(self.checkpoint_file, 'r') as f:
                    content = f.read().strip()
                    if content:
                        op_return_number = int(content)
                        self.logger.info(
                            "Checkpoint loaded",
                            op_return_number=op_return_number
                        )
                        return op_return_number
            except Exception as e:
                self.logger.warning(
                    "Failed to load checkpoint",
                    error=str(e)
                )
        return 0
    
    def save_checkpoint(self, op_return_number: int) -> None:
        """
        Save the current OP_RETURN number to checkpoint file.
        
        Args:
            op_return_number: Current OP_RETURN number
        """
        try:
            with open(self.checkpoint_file, 'w') as f:
                f.write(str(op_return_number))
        except Exception as e:
            self.logger.warning(
                "Failed to save checkpoint",
                error=str(e)
            )
    
    def get_last_op_return_number_from_db(self) -> int:
        """
        Get the last OP_RETURN number from database.
        
        Returns:
            Last op_return_number in database, or 0 if empty
        """
        try:
            result = self.db.query(
                Message.op_return_number
            ).order_by(
                Message.op_return_number.desc()
            ).first()
            
            if result:
                return result[0]
        except Exception as e:
            self.logger.warning(
                "Failed to query last OP_RETURN number",
                error=str(e)
            )
        return 0
    
    def get_last_processed_block_height(self) -> Optional[int]:
        """
        Get the last processed block height from processed_blocks table.
        
        Returns:
            Last processed block height, or None if no blocks processed
        """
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
    
    def initialize_op_return_number(self, resume: bool = True) -> int:
        """
        Initialize the OP_RETURN number counter.
        
        Args:
            resume: If True, resume from checkpoint or DB
            
        Returns:
            Starting OP_RETURN number (next number to use, so if last is 0, return 1)
        """
        if resume:
            # Try database first (most reliable)
            db_number = self.get_last_op_return_number_from_db()
            if db_number >= 0:  # 0 is valid, means no messages yet
                # Verify that a message with this number actually exists
                message_exists = self.db.query(Message).filter_by(op_return_number=db_number).first()
                if message_exists:
                    # Next number should be db_number + 1
                    next_number = db_number + 1
                    self.current_op_return_number = next_number
                    self.logger.info(
                        "Initialized OP_RETURN number from database",
                        last_op_return_number=db_number,
                        next_op_return_number=next_number
                    )
                    return next_number
                else:
                    self.logger.warning(
                        "Database has op_return_number but no message exists, resetting to 0",
                        db_number=db_number
                    )
                    # Reset checkpoint if inconsistent
                    self.save_checkpoint(0)
                    self.current_op_return_number = 0
                    return 0
            
            # Try checkpoint as fallback
            checkpoint_number = self.load_checkpoint()
            if checkpoint_number > 0:
                # Verify consistency: check if checkpoint matches DB
                total_messages = self.db.query(Message).count()
                if total_messages == 0:
                    self.logger.warning(
                        "Checkpoint inconsistent with database (no messages but checkpoint > 0), resetting",
                        checkpoint_number=checkpoint_number
                    )
                    self.save_checkpoint(0)
                    self.current_op_return_number = 0
                    return 0
                else:
                    # Verify checkpoint is >= last message number
                    last_db_number = self.get_last_op_return_number_from_db()
                    if checkpoint_number < last_db_number:
                        self.logger.warning(
                            "Checkpoint is behind database, using database value",
                            checkpoint_number=checkpoint_number,
                            last_db_number=last_db_number
                        )
                        self.current_op_return_number = last_db_number + 1
                        return last_db_number + 1
                    else:
                        self.current_op_return_number = checkpoint_number
                        self.logger.info(
                            "Initialized OP_RETURN number from checkpoint",
                            op_return_number=checkpoint_number
                        )
                        return checkpoint_number
        
        self.current_op_return_number = 0
        return 0
    
    def extract_from_block_range(
        self,
        start_height: Optional[int] = None,
        end_height: Optional[int] = None,
        batch_size: int = 1000,
        checkpoint_interval: int = 100,
        resume_from_db: bool = True
    ) -> None:
        """
        Extract messages from a range of blocks.
        
        Args:
            start_height: Starting block height (None = resume from last processed block or 0)
            end_height: Ending block height (None = current blockchain height)
            batch_size: Number of messages to insert per batch
            checkpoint_interval: Save checkpoint every N blocks
            resume_from_db: If True, resume from last processed block if start_height is None
        """
        # Determine start_height: use provided, or resume from DB, or start from 0
        if start_height is None:
            if resume_from_db:
                last_processed = self.get_last_processed_block_height()
                if last_processed is not None:
                    start_height = last_processed + 1
                    self.logger.info(
                        "Resuming from last processed block",
                        last_processed_height=last_processed,
                        start_height=start_height
                    )
                else:
                    start_height = 0
                    self.logger.info(
                        "No processed blocks found, starting from block 0"
                    )
            else:
                start_height = 0
        
        if end_height is None:
            end_height = self.rpc.get_block_count()
        
        self.logger.info(
            "Starting message extraction",
            start_height=start_height,
            end_height=end_height,
            total_blocks=end_height - start_height + 1
        )
        
        # Initialize OP_RETURN number
        self.initialize_op_return_number(resume=True)
        
        start_time = time.time()
        blocks_processed = 0
        messages_extracted = 0
        batch_buffer = []
        
        try:
            for block_height in range(start_height, end_height + 1):
                try:
                    # Get block directly by height (single RPC call instead of two)
                    block = self.rpc.get_block_by_height(block_height)
                    block_hash = block.get("hash", "")
                    
                    # Extract OP_RETURN messages
                    messages, next_op_return_number = self.extractor.extract_op_returns_from_block(
                        block=block,
                        start_op_return_number=self.current_op_return_number
                    )
                    
                    # Verify consistency: op_return_number should only increment if messages were found
                    if len(messages) == 0 and next_op_return_number > self.current_op_return_number:
                        self.logger.warning(
                            "Inconsistency detected: op_return_number incremented but no messages found",
                            block_height=block_height,
                            current_op_return_number=self.current_op_return_number,
                            next_op_return_number=next_op_return_number,
                            messages_count=len(messages)
                        )
                        # Reset to current value to maintain consistency
                        next_op_return_number = self.current_op_return_number
                    
                    # Count decoded messages (human-readable or with MIME type)
                    decoded_count = sum(
                        1 for m in messages 
                        if m.is_human_readable or m.mime_type is not None
                    )
                    
                    # Add messages to batch buffer
                    batch_buffer.extend(messages)
                    messages_extracted += len(messages)
                    self.current_op_return_number = next_op_return_number
                    
                    # Add to processed_blocks buffer (batch commit)
                    self.processed_blocks_buffer.append({
                        "height": block_height,
                        "block_hash": block_hash,
                        "block_timestamp": datetime.fromtimestamp(block.get("time", 0), tz=timezone.utc) if block.get("time") else None,
                        "op_return_count": len(messages),
                        "op_return_decoded_count": decoded_count
                    })
                    
                    # Insert batch when buffer is full
                    if len(batch_buffer) >= batch_size:
                        self._insert_batch(batch_buffer)
                        batch_buffer = []
                    
                    blocks_processed += 1
                    
                    # Progress logging and periodic flush
                    if blocks_processed % 100 == 0:
                        # Flush message buffer periodically even if not full (every 100 blocks)
                        if batch_buffer:
                            self._insert_batch(batch_buffer)
                            batch_buffer = []
                        # Flush processed_blocks buffer (safety flush)
                        if self.processed_blocks_buffer:
                            self._insert_processed_blocks_batch(self.processed_blocks_buffer)
                            self.processed_blocks_buffer = []
                        elapsed = time.time() - start_time
                        rate = blocks_processed / elapsed if elapsed > 0 else 0
                        remaining_blocks = end_height - block_height
                        eta_seconds = remaining_blocks / rate if rate > 0 else 0
                        
                        self.logger.info(
                            "Extraction progress",
                            block_height=block_height,
                            blocks_processed=blocks_processed,
                            messages_extracted=messages_extracted,
                            current_op_return_number=self.current_op_return_number,
                            blocks_per_second=f"{rate:.2f}",
                            eta_seconds=int(eta_seconds),
                            buffer_size=len(batch_buffer)
                        )
                    
                    # Checkpoint save and flush buffer
                    if blocks_processed % checkpoint_interval == 0:
                        # Flush message buffer before checkpoint
                        if batch_buffer:
                            self._insert_batch(batch_buffer)
                            batch_buffer = []
                        # Flush processed_blocks buffer before checkpoint
                        if self.processed_blocks_buffer:
                            self._insert_processed_blocks_batch(self.processed_blocks_buffer)
                            self.processed_blocks_buffer = []
                        self.save_checkpoint(self.current_op_return_number)
                        self.logger.debug(
                            "Checkpoint saved",
                            op_return_number=self.current_op_return_number,
                            block_height=block_height
                        )
                
                except KeyboardInterrupt:
                    self.logger.info("Extraction interrupted by user")
                    # Save remaining batches and checkpoint
                    if batch_buffer:
                        self._insert_batch(batch_buffer)
                    if self.processed_blocks_buffer:
                        self._insert_processed_blocks_batch(self.processed_blocks_buffer)
                    self.save_checkpoint(self.current_op_return_number)
                    raise
                
                except Exception as e:
                    self.logger.error(
                        "Failed to process block",
                        block_height=block_height,
                        error=str(e)
                    )
                    # Continue with next block
                    continue
            
            # Insert remaining messages
            if batch_buffer:
                self._insert_batch(batch_buffer)
            
            # Insert remaining processed_blocks
            if self.processed_blocks_buffer:
                self._insert_processed_blocks_batch(self.processed_blocks_buffer)
            
            # Final checkpoint
            self.save_checkpoint(self.current_op_return_number)
            
            elapsed = time.time() - start_time
            self.logger.info(
                "Extraction completed",
                blocks_processed=blocks_processed,
                messages_extracted=messages_extracted,
                final_op_return_number=self.current_op_return_number,
                total_time_seconds=int(elapsed),
                blocks_per_second=f"{blocks_processed / elapsed:.2f}" if elapsed > 0 else "0"
            )
        
        except Exception as e:
            self.logger.error(
                "Extraction failed",
                error=str(e)
            )
            # Save checkpoint on error
            self.save_checkpoint(self.current_op_return_number)
            raise
    
    def extract_from_block_range_parallel(
        self,
        start_height: Optional[int] = None,
        end_height: Optional[int] = None,
        batch_size: int = 1000,
        checkpoint_interval: int = 100,
        resume_from_db: bool = True,
        max_workers: int = 8
    ) -> None:
        """
        Extract messages from a range of blocks using parallel processing.
        
        This method processes multiple blocks in parallel while maintaining
        sequential numbering of op_return_number using an atomic counter.
        
        Args:
            start_height: Starting block height (None = resume from last processed block or 0)
            end_height: Ending block height (None = current blockchain height)
            batch_size: Number of messages to insert per batch
            checkpoint_interval: Save checkpoint every N blocks
            resume_from_db: If True, resume from last processed block if start_height is None
            max_workers: Maximum number of parallel workers
        """
        # Determine start_height: use provided, or resume from DB, or start from 0
        if start_height is None:
            if resume_from_db:
                last_processed = self.get_last_processed_block_height()
                if last_processed is not None:
                    start_height = last_processed + 1
                    self.logger.info(
                        "Resuming from last processed block (parallel)",
                        last_processed_height=last_processed,
                        start_height=start_height
                    )
                else:
                    start_height = 0
                    self.logger.info(
                        "No processed blocks found, starting from block 0 (parallel)"
                    )
            else:
                start_height = 0
        
        if end_height is None:
            end_height = self.rpc.get_block_count()
        
        self.logger.info(
            "Starting parallel message extraction",
            start_height=start_height,
            end_height=end_height,
            total_blocks=end_height - start_height + 1,
            max_workers=max_workers
        )
        
        # Initialize OP_RETURN number
        self.initialize_op_return_number(resume=True)
        
        # Initialize atomic counter
        self.op_return_counter = AtomicCounter(initial_value=self.current_op_return_number)
        
        start_time = time.time()
        blocks_processed = 0
        messages_extracted = 0
        batch_buffer = []
        
        def process_block(block_height: int) -> Tuple[int, List[Message], int, Dict[str, Any]]:
            """
            Process a single block and return results.
            
            Returns:
                Tuple of (block_height, messages, op_return_count, block_info)
            """
            try:
                # Small delay to avoid overwhelming RPC (rate limiting)
                # This helps prevent "Request-sent" errors
                time.sleep(0.01)  # 10ms delay between RPC calls
                
                # Get block directly by height (single RPC call instead of two)
                block = self.rpc.get_block_by_height(block_height)
                block_hash = block.get("hash", "")
                
                # Extract OP_RETURN messages (without numbering for now)
                messages = self.extractor.extract_op_returns_from_block_raw(block)
                
                # Reserve number range atomically BEFORE assigning
                num_op_returns = len(messages)
                if num_op_returns > 0:
                    start_number = self.op_return_counter.reserve_range(num_op_returns)
                    
                    # Assign sequential numbers to messages
                    for i, msg in enumerate(messages):
                        msg.op_return_number = start_number + i
                else:
                    start_number = None
                
                # Count decoded messages
                decoded_count = sum(
                    1 for m in messages 
                    if m.is_human_readable or m.mime_type is not None
                )
                
                # Prepare block info
                block_info = {
                    "height": block_height,
                    "block_hash": block_hash,
                    "block_timestamp": datetime.fromtimestamp(
                        block.get("time", 0), tz=timezone.utc
                    ) if block.get("time") else None,
                    "op_return_count": num_op_returns,
                    "op_return_decoded_count": decoded_count
                }
                
                return block_height, messages, num_op_returns, block_info
                
            except Exception as e:
                self.logger.error(
                    "Failed to process block (parallel)",
                    block_height=block_height,
                    error=str(e)
                )
                # Return empty results
                return block_height, [], 0, {
                    "height": block_height,
                    "block_hash": "",
                    "block_timestamp": None,
                    "op_return_count": 0,
                    "op_return_decoded_count": 0
                }
        
        try:
            # Process blocks in batches to maintain order and avoid memory issues
            # Larger batches for better parallelization (server can handle it)
            block_range = list(range(start_height, end_height + 1))
            batch_size_blocks = min(200, checkpoint_interval)  # Process blocks in larger batches for better parallelization
            
            for batch_start in range(0, len(block_range), batch_size_blocks):
                batch_heights = block_range[batch_start:batch_start + batch_size_blocks]
                
                # Process this batch in parallel
                results_by_height = {}
                
                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    # Submit all blocks in batch
                    future_to_height = {
                        executor.submit(process_block, h): h 
                        for h in batch_heights
                    }
                    
                    # Collect results as they complete
                    for future in as_completed(future_to_height):
                        block_height, messages, count, block_info = future.result()
                        results_by_height[block_height] = (messages, count, block_info)
                
                # Process results in order (by block_height)
                for block_height in sorted(results_by_height.keys()):
                    messages, count, block_info = results_by_height[block_height]
                    
                    # Add messages to buffer
                    batch_buffer.extend(messages)
                    messages_extracted += count
                    blocks_processed += 1
                    
                    # Add to processed_blocks buffer
                    self.processed_blocks_buffer.append(block_info)
                    
                    # Insert batch when full
                    if len(batch_buffer) >= batch_size:
                        self._insert_batch(batch_buffer)
                        batch_buffer = []
                    
                    # Periodic flush and checkpoint
                    if blocks_processed % 100 == 0:
                        # Flush message buffer
                        if batch_buffer:
                            self._insert_batch(batch_buffer)
                            batch_buffer = []
                        
                        # Flush processed_blocks buffer
                        if self.processed_blocks_buffer:
                            self._insert_processed_blocks_batch(self.processed_blocks_buffer)
                            self.processed_blocks_buffer = []
                        
                        # Update counter
                        self.current_op_return_number = self.op_return_counter.get()
                        
                        # Log progress
                        elapsed = time.time() - start_time
                        rate = blocks_processed / elapsed if elapsed > 0 else 0
                        remaining_blocks = end_height - block_height
                        eta_seconds = remaining_blocks / rate if rate > 0 else 0
                        
                        self.logger.info(
                            "Extraction progress (parallel)",
                            block_height=block_height,
                            blocks_processed=blocks_processed,
                            messages_extracted=messages_extracted,
                            current_op_return_number=self.current_op_return_number,
                            blocks_per_second=f"{rate:.2f}",
                            eta_seconds=int(eta_seconds),
                            buffer_size=len(batch_buffer),
                            workers=max_workers
                        )
                    
                    # Checkpoint save
                    if blocks_processed % checkpoint_interval == 0:
                        # Flush buffers before checkpoint
                        if batch_buffer:
                            self._insert_batch(batch_buffer)
                            batch_buffer = []
                        if self.processed_blocks_buffer:
                            self._insert_processed_blocks_batch(self.processed_blocks_buffer)
                            self.processed_blocks_buffer = []
                        
                        # Update counter and save checkpoint
                        self.current_op_return_number = self.op_return_counter.get()
                        self.save_checkpoint(self.current_op_return_number)
                        
                        self.logger.debug(
                            "Checkpoint saved (parallel)",
                            op_return_number=self.current_op_return_number,
                            block_height=block_height
                        )
            
            # Insert remaining messages and blocks
            if batch_buffer:
                self._insert_batch(batch_buffer)
            if self.processed_blocks_buffer:
                self._insert_processed_blocks_batch(self.processed_blocks_buffer)
            
            # Final checkpoint
            self.current_op_return_number = self.op_return_counter.get()
            self.save_checkpoint(self.current_op_return_number)
            
            elapsed = time.time() - start_time
            self.logger.info(
                "Extraction completed (parallel)",
                blocks_processed=blocks_processed,
                messages_extracted=messages_extracted,
                final_op_return_number=self.current_op_return_number,
                total_time_seconds=int(elapsed),
                blocks_per_second=f"{blocks_processed / elapsed:.2f}" if elapsed > 0 else "0",
                workers=max_workers
            )
        
        except KeyboardInterrupt:
            self.logger.info("Extraction interrupted by user (parallel)")
            # Save remaining batches and checkpoint
            try:
                if batch_buffer:
                    self._insert_batch(batch_buffer)
                if self.processed_blocks_buffer:
                    self._insert_processed_blocks_batch(self.processed_blocks_buffer)
                self.current_op_return_number = self.op_return_counter.get()
                self.save_checkpoint(self.current_op_return_number)
            except Exception as e:
                self.logger.warning(
                    "Failed to save final checkpoint on interrupt",
                    error=str(e)
                )
                # Try to save checkpoint anyway
                try:
                    self.current_op_return_number = self.op_return_counter.get()
                    self.save_checkpoint(self.current_op_return_number)
                except Exception:
                    pass
            raise
        
        except Exception as e:
            self.logger.error(
                "Extraction failed (parallel)",
                error=str(e)
            )
            # Save checkpoint on error (try to save even if there was an error)
            try:
                self.current_op_return_number = self.op_return_counter.get()
                self.save_checkpoint(self.current_op_return_number)
            except Exception as checkpoint_error:
                self.logger.warning(
                    "Failed to save checkpoint on error",
                    error=str(checkpoint_error)
                )
            raise
    
    def _insert_processed_blocks_batch(self, blocks_data: List[Dict[str, Any]]) -> None:
        """
        Insert or update processed_blocks records in batch.
        
        Args:
            blocks_data: List of dicts with block data
        """
        if not blocks_data:
            return
        
        try:
            for block_data in blocks_data:
                existing = self.db.query(ProcessedBlock).filter_by(height=block_data["height"]).first()
                if existing:
                    existing.block_hash = block_data["block_hash"]
                    existing.op_return_count = block_data["op_return_count"]
                    existing.op_return_decoded_count = block_data["op_return_decoded_count"]
                    existing.timestamp = block_data["block_timestamp"]
                    existing.processed_at = datetime.now(timezone.utc)
                else:
                    processed_block = ProcessedBlock(
                        height=block_data["height"],
                        block_hash=block_data["block_hash"],
                        op_return_count=block_data["op_return_count"],
                        op_return_decoded_count=block_data["op_return_decoded_count"],
                        timestamp=block_data["block_timestamp"]
                    )
                    self.db.add(processed_block)
            
            self.db.commit()
            self.logger.debug(
                "Processed blocks batch inserted",
                count=len(blocks_data),
                height_range=f"{min(b['height'] for b in blocks_data)}-{max(b['height'] for b in blocks_data)}"
            )
        except Exception as e:
            self.db.rollback()
            self.logger.warning(
                "Failed to insert processed_blocks batch",
                count=len(blocks_data),
                error=str(e)
            )
    
    def _insert_batch(self, messages: List[Message]) -> None:
        """
        Insert a batch of messages into the database.
        
        Args:
            messages: List of Message objects to insert
        """
        if not messages:
            return
        
        try:
            self.db.bulk_save_objects(messages)
            self.db.commit()
            
            self.logger.info(
                "Batch inserted successfully",
                count=len(messages),
                op_return_range=f"{min(m.op_return_number for m in messages)}-{max(m.op_return_number for m in messages)}"
            )
        except IntegrityError as e:
            # Handle duplicate key violations (UniqueViolation)
            error_msg = str(e)
            if "UniqueViolation" in error_msg and "uq_messages_txid_vout_index" in error_msg:
                self.db.rollback()
                self.db.expunge_all()
                
                self.logger.warning(
                    "Duplicate messages detected, filtering and retrying",
                    count=len(messages),
                    error=error_msg[:200]
                )
                
                # Get all (txid, vout_index) pairs from messages
                message_keys = [(msg.txid, msg.vout_index) for msg in messages]
                
                # Query existing messages in batch (more efficient)
                from sqlalchemy import tuple_
                existing_messages = self.db.query(Message.txid, Message.vout_index).filter(
                    tuple_(Message.txid, Message.vout_index).in_(message_keys)
                ).all()
                existing_keys = set(existing_messages)
                
                # Filter messages that don't exist yet
                new_messages = [
                    msg for msg in messages
                    if (msg.txid, msg.vout_index) not in existing_keys
                ]
                
                if new_messages:
                    self.logger.info(
                        "Retrying batch insert after filtering duplicates",
                        original_count=len(messages),
                        new_count=len(new_messages),
                        duplicates=len(messages) - len(new_messages)
                    )
                    # Retry with filtered messages
                    try:
                        self.db.bulk_save_objects(new_messages)
                        self.db.commit()
                        self.logger.info(
                            "Batch inserted successfully (after duplicate filtering)",
                            count=len(new_messages),
                            duplicates_skipped=len(messages) - len(new_messages)
                        )
                    except Exception as retry_error:
                        self.db.rollback()
                        self.db.expunge_all()
                        self.logger.error(
                            "Failed to insert batch after duplicate filtering",
                            error=str(retry_error),
                            count=len(new_messages)
                        )
                        raise
                else:
                    self.logger.warning(
                        "All messages in batch were duplicates, skipping",
                        count=len(messages)
                    )
            else:
                # Other IntegrityError, re-raise
                self.db.rollback()
                self.db.expunge_all()
                raise
                
        except Exception as e:
            self.db.rollback()
            # Ensure session is usable after rollback
            self.db.expunge_all()
            
            error_msg = str(e)
            self.logger.error(
                "Failed to insert batch",
                error=error_msg,
                count=len(messages)
            )
            
            # If it's a NULL character error, try inserting one by one to identify problematic messages
            if "NUL" in error_msg or "0x00" in error_msg:
                self.logger.warning(
                    "NULL character detected, attempting individual inserts to identify problematic messages"
                )
                successful = 0
                failed = 0
                for msg in messages:
                    try:
                        # Clean any remaining NULL characters
                        if msg.decoded_text:
                            msg.decoded_text = msg.decoded_text.replace('\x00', '') or None
                        
                        self.db.add(msg)
                        self.db.commit()
                        successful += 1
                    except Exception as msg_error:
                        self.db.rollback()
                        self.db.expunge_all()
                        failed += 1
                        self.logger.warning(
                            "Failed to insert individual message",
                            op_return_number=msg.op_return_number,
                            txid=msg.txid,
                            error=str(msg_error)
                        )
                
                self.logger.info(
                    "Individual insert results",
                    successful=successful,
                    failed=failed,
                    total=len(messages)
                )
            else:
                raise


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Extract OP_RETURN messages from Bitcoin blockchain"
    )
    parser.add_argument(
        "--start-height",
        type=int,
        default=None,
        help="Starting block height (default: resume from last processed block, or 0 if none)"
    )
    parser.add_argument(
        "--end-height",
        type=int,
        default=None,
        help="Ending block height (default: current blockchain height)"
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
        help="Save checkpoint every N blocks (default: 100)"
    )
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="Don't resume from checkpoint or database (start from 0 or --start-height)"
    )
    parser.add_argument(
        "--skip-creator-address",
        action="store_true",
        help="Skip extraction of creator_address (faster, can be reindexed later)"
    )
    parser.add_argument(
        "--parallel",
        action="store_true",
        help="Use parallel processing (faster but uses more resources)"
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=2,
        help="Maximum number of parallel workers (default: 2, only used with --parallel). Increase carefully if RPC 'Request-sent' errors occur."
    )
    
    args = parser.parse_args()
    
    # Setup logging
    logging.basicConfig(
        level=logging.INFO,
        format="%(message)s",
    )
    
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.add_log_level,
            structlog.processors.JSONRenderer()
        ],
        logger_factory=structlog.PrintLoggerFactory(),
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        cache_logger_on_first_use=True,
    )
    
    logger.info(
        "Starting message extraction script",
        start_height=args.start_height,
        end_height=args.end_height,
        batch_size=args.batch_size,
        checkpoint_interval=args.checkpoint_interval,
        skip_creator_address=args.skip_creator_address,
        parallel=args.parallel,
        max_workers=args.max_workers if args.parallel else 1
    )
    
    # Initialize database connection
    try:
        db_session = SessionLocal()
    except Exception as e:
        logger.error("Failed to connect to database", error=str(e))
        sys.exit(1)
    
    # Initialize Bitcoin RPC
    try:
        bitcoin_rpc = BitcoinRPCService()
    except Exception as e:
        logger.error("Failed to initialize Bitcoin RPC", error=str(e))
        sys.exit(1)
    
    # Create extraction service
    service = MessageExtractionService(db_session, bitcoin_rpc, skip_creator_address=args.skip_creator_address)
    
    # Initialize OP_RETURN number
    service.initialize_op_return_number(resume=not args.no_resume)
    
    # Run extraction
    try:
        if args.parallel:
            service.extract_from_block_range_parallel(
                start_height=args.start_height,
                end_height=args.end_height,
                batch_size=args.batch_size,
                checkpoint_interval=args.checkpoint_interval,
                resume_from_db=not args.no_resume,
                max_workers=args.max_workers
            )
        else:
            service.extract_from_block_range(
                start_height=args.start_height,
                end_height=args.end_height,
                batch_size=args.batch_size,
                checkpoint_interval=args.checkpoint_interval,
                resume_from_db=not args.no_resume
            )
    except KeyboardInterrupt:
        logger.info("Extraction interrupted by user")
        sys.exit(0)
    except Exception as e:
        logger.error("Extraction failed", error=str(e))
        sys.exit(1)
    finally:
        db_session.close()


if __name__ == "__main__":
    main()

