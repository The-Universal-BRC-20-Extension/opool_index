#!/usr/bin/env python3
"""
Diagnostic script to verify database integrity
after RPC errors or other issues.

This script checks:
- Gaps in op_return_number
- Missing blocks in processed_blocks
- Inconsistencies between messages and processed_blocks
- Duplicates
"""

import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.database.connection import SessionLocal
from src.models.message import Message
from src.models.processed_block import ProcessedBlock
from sqlalchemy import func, text
import structlog

logger = structlog.get_logger()


def check_op_return_gaps(db):
    """Check for gaps in op_return_number."""
    logger.info("Checking op_return_number gaps...")
    
    # Get all op_return_numbers ordered
    result = db.query(Message.op_return_number).order_by(
        Message.op_return_number
    ).all()
    
    if not result:
        logger.warning("No messages found in database")
        return
    
    op_return_numbers = [r[0] for r in result]
    min_op_return = min(op_return_numbers)
    max_op_return = max(op_return_numbers)
    
    logger.info(
        "op_return_number range",
        min=min_op_return,
        max=max_op_return,
        total=len(op_return_numbers)
    )
    
    # Check for gaps
    gaps = []
    for i in range(len(op_return_numbers) - 1):
        if op_return_numbers[i + 1] - op_return_numbers[i] > 1:
            gaps.append({
                "from": op_return_numbers[i],
                "to": op_return_numbers[i + 1],
                "gap_size": op_return_numbers[i + 1] - op_return_numbers[i] - 1
            })
    
    if gaps:
        logger.warning(
            "Found gaps in op_return_number",
            gap_count=len(gaps),
            gaps=gaps[:10]  # Show first 10 gaps
        )
    else:
        logger.info("No gaps found in op_return_number - OK")
    
    return gaps


def check_block_coverage(db):
    """Check processed block coverage."""
    logger.info("Checking block coverage...")
    
    # Get block height range
    result = db.query(
        func.min(ProcessedBlock.height),
        func.max(ProcessedBlock.height),
        func.count(ProcessedBlock.height)
    ).first()
    
    if not result or result[0] is None:
        logger.warning("No processed blocks found")
        return
    
    min_height, max_height, block_count = result
    
    logger.info(
        "Processed blocks range",
        min_height=min_height,
        max_height=max_height,
        total_blocks=block_count,
        expected_blocks=max_height - min_height + 1
    )
    
    # Check for missing blocks
    if max_height - min_height + 1 != block_count:
        missing_count = (max_height - min_height + 1) - block_count
        logger.warning(
            "Missing blocks detected",
            missing_count=missing_count
        )
        
        # Find missing blocks
        all_heights = set(range(min_height, max_height + 1))
        processed_heights = set(
            r[0] for r in db.query(ProcessedBlock.height).all()
        )
        missing_heights = sorted(all_heights - processed_heights)
        
        if missing_heights:
            logger.warning(
                "Missing block heights",
                count=len(missing_heights),
                first_10=missing_heights[:10]
            )
    else:
        logger.info("All blocks in range are processed - OK")
    
    return max_height - min_height + 1 == block_count


def check_message_block_consistency(db):
    """Check consistency between messages and processed_blocks."""
    logger.info("Checking message-block consistency...")
    
    # Get blocks that have messages but are not in processed_blocks
    result = db.execute(text("""
        SELECT DISTINCT m.block_height
        FROM messages m
        LEFT JOIN processed_blocks pb ON m.block_height = pb.height
        WHERE pb.height IS NULL
        ORDER BY m.block_height
        LIMIT 20
    """))
    
    orphan_blocks = [r[0] for r in result]
    
    if orphan_blocks:
        logger.warning(
            "Messages found for blocks not in processed_blocks",
            count=len(orphan_blocks),
            block_heights=orphan_blocks
        )
    else:
        logger.info("All message blocks are in processed_blocks - OK")
    
    # Get processed blocks with no messages
    result = db.execute(text("""
        SELECT pb.height
        FROM processed_blocks pb
        LEFT JOIN messages m ON pb.height = m.block_height
        WHERE m.block_height IS NULL
        ORDER BY pb.height
        LIMIT 20
    """))
    
    empty_blocks = [r[0] for r in result]
    
    if empty_blocks:
        logger.info(
            "Processed blocks with no messages (normal if block has no OP_RETURN)",
            count=len(empty_blocks),
            block_heights=empty_blocks[:10]
        )
    
    return len(orphan_blocks) == 0


def check_duplicates(db):
    """Check for duplicates."""
    logger.info("Checking for duplicates...")
    
    # Check duplicate op_return_numbers
    result = db.execute(text("""
        SELECT op_return_number, COUNT(*) as count
        FROM messages
        GROUP BY op_return_number
        HAVING COUNT(*) > 1
        ORDER BY count DESC
        LIMIT 10
    """))
    
    duplicates = [(r[0], r[1]) for r in result]
    
    if duplicates:
        logger.error(
            "Duplicate op_return_numbers found",
            duplicates=duplicates
        )
    else:
        logger.info("No duplicate op_return_numbers - OK")
    
    # Check duplicate processed blocks
    result = db.execute(text("""
        SELECT height, COUNT(*) as count
        FROM processed_blocks
        GROUP BY height
        HAVING COUNT(*) > 1
        ORDER BY count DESC
        LIMIT 10
    """))
    
    duplicate_blocks = [(r[0], r[1]) for r in result]
    
    if duplicate_blocks:
        logger.error(
            "Duplicate processed blocks found",
            duplicates=duplicate_blocks
        )
    else:
        logger.info("No duplicate processed blocks - OK")
    
    return len(duplicates) == 0 and len(duplicate_blocks) == 0


def check_sequence_integrity(db):
    """Check sequence integrity."""
    logger.info("Checking sequence integrity...")
    
    # Check if op_return_numbers are sequential where they should be
    # (within the same block, they should be sequential)
    result = db.execute(text("""
        SELECT 
            block_height,
            MIN(op_return_number) as min_op_return,
            MAX(op_return_number) as max_op_return,
            COUNT(*) as message_count,
            MAX(op_return_number) - MIN(op_return_number) + 1 as expected_count
        FROM messages
        GROUP BY block_height
        HAVING COUNT(*) != (MAX(op_return_number) - MIN(op_return_number) + 1)
        ORDER BY block_height DESC
        LIMIT 10
    """))
    
    inconsistencies = []
    for r in result:
        inconsistencies.append({
            "block_height": r[0],
            "min_op_return": r[1],
            "max_op_return": r[2],
            "message_count": r[3],
            "expected_count": r[4]
        })
    
    if inconsistencies:
        logger.warning(
            "Sequence inconsistencies found within blocks",
            count=len(inconsistencies),
            examples=inconsistencies
        )
    else:
        logger.info("Sequence integrity OK within blocks")
    
    return len(inconsistencies) == 0


def main():
    """Main diagnostic function."""
    db = SessionLocal()
    
    try:
        logger.info("Starting database integrity check...")
        
        # Run all checks
        gaps = check_op_return_gaps(db)
        block_coverage_ok = check_block_coverage(db)
        consistency_ok = check_message_block_consistency(db)
        no_duplicates = check_duplicates(db)
        sequence_ok = check_sequence_integrity(db)
        
        # Summary
        logger.info("=" * 60)
        logger.info("DIAGNOSTIC SUMMARY")
        logger.info("=" * 60)
        
        all_ok = (
            (gaps is None or len(gaps) == 0) and
            block_coverage_ok and
            consistency_ok and
            no_duplicates and
            sequence_ok
        )
        
        if all_ok:
            logger.info("[OK] Database integrity: OK - No corruption detected")
            logger.info("")
            logger.info("The RPC errors did NOT corrupt the database.")
            logger.info("The daemon handled errors gracefully and continued processing.")
        else:
            logger.warning("[WARNING] Database integrity: ISSUES DETECTED")
            logger.warning("")
            logger.warning("Some inconsistencies were found. Review the details above.")
            logger.warning("This may indicate:")
            logger.warning("1. Missing blocks due to RPC errors")
            logger.warning("2. Gaps in op_return_number sequence")
            logger.warning("3. Orphaned messages")
        
        logger.info("=" * 60)
        
    except Exception as e:
        logger.error("Diagnostic error", error=str(e))
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    main()



