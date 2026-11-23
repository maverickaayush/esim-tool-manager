"""
Minimal OS/distro detection.

Debian/Ubuntu-family Linux uses apt. Windows uses Chocolatey or WinGet
through installer.py. macOS is detected but has no package actions.
"""

from __future__ import annotations

import platform
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class OSInfo:
    system: str              # "Linux", "Windows", "Darwin"
    distro_id: Optional[str] = None     # e.g. "ubuntu"
    distro_version: Optional[str] = None  # e.g. "25.04"
    distro_codename: Optional[str] = None  # e.g. "plucky"


def detect_os() -> OSInfo:
    system = platform.system()
    if system != "Linux":
        return OSInfo(system=system)

    os_release = Path("/etc/os-release")
    distro_id = distro_version = distro_codename = None
    if os_release.exists():
        text = os_release.read_text(encoding="utf-8", errors="ignore")
        parsed = {}
        for line in text.splitlines():
            if "=" in line:
                key, _, value = line.partition("=")
                parsed[key.strip()] = value.strip().strip('"')
        distro_id = parsed.get("ID")
        distro_version = parsed.get("VERSION_ID")
        distro_codename = parsed.get("VERSION_CODENAME")

    return OSInfo(
        system=system,
        distro_id=distro_id,
        distro_version=distro_version,
        distro_codename=distro_codename,
    )


def is_apt_based(info: OSInfo) -> bool:
    return info.system == "Linux" and (info.distro_id or "") in {
        "ubuntu",
        "debian",
        "linuxmint",
        "pop",
    }
