"""User preferences and generic shell environment exports.

This module does not know eSim's internal settings format. It stores tool
preferences and optional PATH variables only. Shell rc changes require an
explicit caller action.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import stat
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger("esim_tool_manager")

_BLOCK_START = "# >>> esim-tool-manager >>>"
_BLOCK_END = "# <<< esim-tool-manager <<<"


@dataclass
class ToolPreference:
    install_path: Optional[str] = None
    preferred_version: Optional[str] = None


@dataclass
class ManagerConfig:
    tools: dict[str, ToolPreference] = field(default_factory=dict)
    last_checked: Optional[str] = None


def config_dir() -> Path:
    return Path.home() / ".config" / "esim-tool-manager"


def config_path() -> Path:
    return config_dir() / "config.json"


def _atomic_write(path: Path, content: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = handle.name
            handle.write(content)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if temporary is not None and os.path.exists(temporary):
            os.unlink(temporary)


def load_config(path: Optional[Path] = None) -> ManagerConfig:
    """Read validated preferences, returning defaults for missing/corrupt data."""
    path = path or config_path()
    if not path.exists():
        return ManagerConfig()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Could not read config %s: %s", path, exc)
        return ManagerConfig()
    if not isinstance(raw, dict) or not isinstance(raw.get("tools", {}), dict):
        logger.warning("Malformed config %s: expected tools object", path)
        return ManagerConfig()
    config = ManagerConfig()
    timestamp = raw.get("last_checked")
    if isinstance(timestamp, str):
        config.last_checked = timestamp
    for name, item in raw.get("tools", {}).items():
        if not isinstance(name, str) or not isinstance(item, dict):
            logger.warning("Ignoring malformed tool preference in %s", path)
            continue
        install_path = item.get("install_path")
        preferred_version = item.get("preferred_version")
        if install_path is not None and not isinstance(install_path, str):
            logger.warning("Ignoring malformed path for %s", name)
            install_path = None
        if preferred_version is not None and not isinstance(preferred_version, str):
            logger.warning("Ignoring malformed preferred version for %s", name)
            preferred_version = None
        config.tools[name] = ToolPreference(install_path, preferred_version)
    return config


def save_config(config: ManagerConfig, path: Optional[Path] = None) -> None:
    """Write preferences atomically with user-only file permissions."""
    path = path or config_path()
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            valid = isinstance(old, dict) and isinstance(old.get("tools", {}), dict)
        except (OSError, json.JSONDecodeError):
            valid = False
        if not valid:
            backup = path.with_name(path.name + ".invalid")
            if backup.exists():
                raise ValueError(f"Refusing to replace malformed config while backup exists: {backup}")
            os.replace(path, backup)
            logger.warning("Preserved malformed config as %s", backup)
    _atomic_write(path, json.dumps(asdict(config), indent=2, sort_keys=True) + "\n")


def set_tool_preference(
    name: str,
    install_path: Optional[str] = None,
    preferred_version: Optional[str] = None,
    path: Optional[Path] = None,
) -> ManagerConfig:
    """Update one preference; omitted values preserve prior settings."""
    if preferred_version is not None and re.fullmatch(r"[0-9][A-Za-z0-9.+:~\-]*", preferred_version) is None:
        raise ValueError(f"Invalid preferred version: {preferred_version}")
    config = load_config(path)
    preference = config.tools.get(name, ToolPreference())
    if install_path is not None:
        if not install_path or "\n" in install_path or "\x00" in install_path:
            raise ValueError("Invalid install path")
        preference.install_path = str(Path(install_path).expanduser().resolve())
    if preferred_version is not None:
        preference.preferred_version = preferred_version
    config.tools[name] = preference
    save_config(config, path)
    return config


def mark_checked(path: Optional[Path] = None) -> None:
    """Store the time of the latest CLI check in UTC."""
    config = load_config(path)
    config.last_checked = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save_config(config, path)


def render_env(config: ManagerConfig) -> str:
    """Return sourceable POSIX shell exports for configured executables."""
    lines = ["# Generated by eSim Tool Manager. Source this file to use these paths."]
    directories: list[str] = []
    for name, preference in sorted(config.tools.items()):
        if not preference.install_path:
            continue
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name) is None:
            logger.warning("Skipping invalid tool name in config: %s", name)
            continue
        if "\n" in preference.install_path or "\x00" in preference.install_path:
            logger.warning("Skipping invalid path for %s", name)
            continue
        executable = Path(preference.install_path).expanduser()
        lines.append(f"export {name.upper()}_PATH={shlex.quote(str(executable))}")
        directory = str(executable.parent)
        if ":" in directory:
            logger.warning("Cannot add %s to POSIX PATH: directory contains ':'", directory)
            continue
        if directory not in directories:
            directories.append(directory)
    for directory in directories:
        lines.append(f'export PATH={shlex.quote(directory)}:"$PATH"')
    return "\n".join(lines) + "\n"


def write_env_file(config: ManagerConfig, output: Optional[Path] = None) -> Path:
    """Write a standalone env file without touching shell startup files."""
    output = output or config_dir() / "esim-tool-manager.env"
    _atomic_write(output, render_env(config))
    return output


def shell_rc_path(shell: Optional[str] = None) -> Path:
    """Select bash or zsh startup file from SHELL."""
    shell_name = Path(shell or os.environ.get("SHELL", "")).name
    if shell_name == "bash":
        return Path.home() / ".bashrc"
    if shell_name == "zsh":
        return Path.home() / ".zshrc"
    raise ValueError("Shell rc apply supports bash or zsh; use the env file for other shells")


def apply_shell_rc(config: ManagerConfig, rc_path: Optional[Path] = None) -> Path:
    """Insert or replace a marked block in a shell rc file when called."""
    rc_path = rc_path or shell_rc_path()
    existing = rc_path.read_text(encoding="utf-8") if rc_path.exists() else ""
    block = f"{_BLOCK_START}\n{render_env(config)}{_BLOCK_END}\n"
    if _BLOCK_START in existing or _BLOCK_END in existing:
        if existing.count(_BLOCK_START) != 1 or existing.count(_BLOCK_END) != 1:
            raise ValueError(f"Multiple eSim Tool Manager blocks in {rc_path}; refusing to edit")
        start = existing.find(_BLOCK_START)
        end = existing.find(_BLOCK_END)
        if start < 0 or end < start:
            raise ValueError(f"Incomplete eSim Tool Manager block in {rc_path}; refusing to edit")
        end += len(_BLOCK_END)
        after = existing[end:]
        if after.startswith("\n"):
            after = after[1:]
        replacement = existing[:start] + block + after
    else:
        replacement = existing.rstrip("\n") + ("\n\n" if existing else "") + block
    mode = stat.S_IMODE(rc_path.stat().st_mode) if rc_path.exists() else 0o600
    _atomic_write(rc_path, replacement, mode)
    return rc_path
