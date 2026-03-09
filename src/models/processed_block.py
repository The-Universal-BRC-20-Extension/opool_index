"""
ProcessedBlock model for tracking block processing.
"""

from sqlalchemy import Column, Integer, String, DateTime
from sqlalchemy.sql import func
from .base import Base


class ProcessedBlock(Base):
    """
    Model representing a processed block in the message extraction system.
    """
    __tablename__ = "processed_blocks"
    
    height = Column(
        Integer,
        primary_key=True,
        comment="Block height"
    )
    block_hash = Column(
        String(64),
        nullable=False,
        index=True,
        comment="Block hash"
    )
    op_return_count = Column(
        Integer,
        nullable=False,
        server_default=func.text('0'),
        comment="Total number of OP_RETURN found in block"
    )
    op_return_decoded_count = Column(
        Integer,
        nullable=False,
        server_default=func.text('0'),
        comment="Number of OP_RETURN successfully decoded"
    )
    processed_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        comment="Timestamp when block was processed"
    )
    timestamp = Column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
        comment="Bitcoin block timestamp"
    )
    
    def __repr__(self) -> str:
        return (
            f"<ProcessedBlock(height={self.height}, "
            f"op_return_count={self.op_return_count}, "
            f"op_return_decoded_count={self.op_return_decoded_count})>"
        )
