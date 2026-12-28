"""File utilities for Upstage MCP server."""

import json
from itertools import count
from pathlib import Path
from typing import Any

import aiofiles


async def async_json_dump(data: Any, filepath: str | Path, **kwargs) -> Path:
    """Create a new JSON file and return its actual path, even after a name collision."""
    path = Path(filepath)
    content = json.dumps(data, **kwargs)
    for index in count():
        candidate = path if not index else path.with_name(f"{path.stem}_{index}{path.suffix}")
        try:
            async with aiofiles.open(candidate, "x", encoding="utf-8") as f:
                await f.write(content)
            return candidate
        except FileExistsError:
            continue


async def async_json_load(filepath: str) -> Any:
    """
    Load JSON data asynchronously to avoid blocking the event loop.
    
    Args:
        filepath: Path to the JSON file to load
        
    Returns:
        Loaded JSON data
    """
    async with aiofiles.open(filepath, 'r', encoding='utf-8') as f:
        content = await f.read()
        return json.loads(content)
