"""Persistent action history for package and configuration changes."""

from __future__ import annotations

import json
import logging
import os
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import config_dir

logger = logging.getLogger("esim_tool_manager")


def action_log_path() -> Path:
    return config_dir() / "actions.log"


def record_action(action: str, tool: str, outcome: str, detail: str = "", path: Optional[Path] = None) -> None:
    """Append one timestamped JSON record; failures are visible in logs."""
    path = path or action_log_path()
    record = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "action": action,
        "tool": tool,
        "outcome": outcome,
        "detail": detail,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
    except OSError as exc:
        logger.error("Could not write action log %s: %s", path, exc)


def recent_actions(limit: int = 20, path: Optional[Path] = None) -> list[dict[str, str]]:
    """Read the latest entries, skipping malformed lines with a warning."""
    if limit < 1:
        raise ValueError("Log limit must be positive")
    path = path or action_log_path()
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8") as handle:
            lines = deque(handle, maxlen=limit)
    except OSError as exc:
        logger.error("Could not read action log %s: %s", path, exc)
        return []
    entries = []
    for line in lines:
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            logger.warning("Skipping malformed action log line in %s", path)
            continue
        if isinstance(entry, dict) and all(key in entry for key in ("at", "action", "tool", "outcome")):
            entries.append(entry)
        else:
            logger.warning("Skipping malformed action log record in %s", path)
    return entries
