"""
JSON serializer utilities for handling datetime and other non-serializable objects.
"""

import json
from datetime import datetime, date
from typing import Any


class JSONEncoder(json.JSONEncoder):
    """Custom JSON encoder that handles datetime objects."""
    
    def default(self, obj: Any) -> Any:
        """Convert non-serializable objects to serializable format."""
        if isinstance(obj, datetime):
            return obj.isoformat()
        elif isinstance(obj, date):
            return obj.isoformat()
        # Let the base class default method raise the TypeError
        return super().default(obj)


def json_dumps(obj: Any, **kwargs) -> str:
    """
    Serialize object to JSON string with datetime support.
    
    Args:
        obj: Object to serialize
        **kwargs: Additional arguments for json.dumps
        
    Returns:
        JSON string
    """
    return json.dumps(obj, cls=JSONEncoder, **kwargs)


def json_dump(obj: Any, fp, **kwargs) -> None:
    """
    Serialize object to JSON file with datetime support.
    
    Args:
        obj: Object to serialize
        fp: File-like object to write to
        **kwargs: Additional arguments for json.dump
    """
    json.dump(obj, fp, cls=JSONEncoder, **kwargs)

