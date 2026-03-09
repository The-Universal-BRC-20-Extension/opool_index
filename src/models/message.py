"""
Message model for OP_RETURN extraction.
"""

from sqlalchemy import Column, Integer, BigInteger, String, DateTime, Text, Boolean
from sqlalchemy.sql import func
from .base import Base


class Message(Base):
    """
    Model representing an OP_RETURN message extracted from Bitcoin blockchain.
    
    This table stores all OP_RETURN outputs from Bitcoin transactions,
    with decoded text for human-readable messages and MIME type detection
    for binary content.
    """
    __tablename__ = "messages"
    
    # Primary key
    id = Column(Integer, primary_key=True, autoincrement=True)
    
    # Sequential numbering
    op_return_number = Column(
        BigInteger,
        nullable=False,
        unique=True,
        comment="Sequential number of OP_RETURN since block 0"
    )
    
    # Blockchain references
    txid = Column(
        String(64),
        nullable=False,
        comment="Bitcoin transaction ID"
    )
    vout_index = Column(
        Integer,
        nullable=False,
        comment="Index of OP_RETURN output in transaction"
    )
    block_height = Column(
        Integer,
        nullable=False,
        index=True,
        comment="Block height"
    )
    block_hash = Column(
        String(64),
        nullable=False,
        comment="Block hash"
    )
    tx_index = Column(
        Integer,
        nullable=False,
        comment="Transaction index in block (0-based, coinbase = 0)"
    )
    timestamp = Column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
        comment="Bitcoin block timestamp"
    )
    
    # Raw data
    raw_data_hex = Column(
        Text,
        nullable=False,
        comment="Raw OP_RETURN data in hexadecimal"
    )
    data_size = Column(
        Integer,
        nullable=False,
        comment="Data size in bytes"
    )
    
    # Decoded data
    decoded_text = Column(
        Text,
        nullable=True,
        comment="Decoded text if human-readable (UTF-8)"
    )
    is_human_readable = Column(
        Boolean,
        nullable=False,
        server_default=func.false(),
        index=True,
        comment="Whether message is human-readable"
    )
    mime_type = Column(
        String(100),
        nullable=True,
        index=True,
        comment="Detected MIME type (e.g., text/plain, application/json, image/png)"
    )
    encoding = Column(
        String(50),
        nullable=True,
        comment="Detected encoding (UTF-8, ASCII, etc.)"
    )
    protocol = Column(
        String(50),
        nullable=True,
        index=True,
        comment="Detected protocol/asset type (e.g., omni, ord, brc-20, stamp)"
    )
    
    # Address information
    creator_address = Column(
        String(100),
        nullable=True,
        index=True,
        comment="Address of the first input (vin[0]) - creator of the OP_RETURN"
    )
    owner_address = Column(
        String(100),
        nullable=True,
        index=True,
        comment="Address of the first output after OP_RETURN (vout[op_return_index + 1]) - owner, can be NULL"
    )
    
    # Metadata
    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        comment="Record creation timestamp"
    )
    
    def __repr__(self) -> str:
        return (
            f"<Message(id={self.id}, op_return_number={self.op_return_number}, "
            f"block_height={self.block_height}, txid={self.txid[:16]}..., "
            f"is_human_readable={self.is_human_readable})>"
        )
