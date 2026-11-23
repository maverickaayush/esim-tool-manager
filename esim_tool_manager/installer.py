"""Tool detection, package installation, and update actions.

Linux uses apt; Windows uses Chocolatey or WinGet. Live Windows execution
has not been verified in this Linux build environment.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .registry import ToolSpec, TOOLS
from .system import OSInfo, detect_os, is_apt_based
from .config import load_config

logger = logging.getLogger("esim_tool_manager")


@dataclass
class CheckResult:
    tool: str
    installed: bool
    version: Optional[str]
    executable_path: Optional[str]


@dataclass
class UpdateStatus:
    tool: str
    installed_version: Optional[str]
    candidate_version: Optional[str]
    update_available: bool


def check_tool(spec: ToolSpec) -> CheckResult:
    preference = load_config().tools.get(spec.name)
    configured = Path(preference.install_path).expanduser() if preference and preference.install_path else None
    if configured is not None and configured.is_file() and os.access(configured, os.X_OK):
        exe = str(configured)
    else:
        if configured is not None:
            logger.warning("Configured executable for %s is not usable: %s", spec.name, configured)
        exe = shutil.which(spec.check_cmd[0])
    if exe is None:
        return CheckResult(tool=spec.name, installed=False, version=None, executable_path=None)

    command = [exe, *spec.check_cmd[1:]] if configured is not None and exe == str(configured) else spec.check_cmd
    try:
        proc = subprocess.run(
            command, capture_output=True, text=True, timeout=10
        )
        output = (proc.stdout or "") + (proc.stderr or "")
    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.warning("Could not run %s: %s", command, exc)
        return CheckResult(tool=spec.name, installed=True, version=None, executable_path=exe)

    if proc.returncode != 0:
        logger.warning("%s version command exited with status %s", spec.name, proc.returncode)
        return CheckResult(tool=spec.name, installed=True, version=None, executable_path=exe)
    match = re.search(spec.version_regex, output)
    version = match.group(1) if match else None
    if match is None:
        logger.warning("Could not parse %s version from its command output", spec.name)
    return CheckResult(tool=spec.name, installed=True, version=version, executable_path=exe)


def check_all() -> list[CheckResult]:
    return [check_tool(spec) for spec in TOOLS]


def _version_key(version: str) -> Optional[tuple[int, ...]]:
    """Extract the numeric upstream version from a tool or apt package version."""
    # apt package versions can include an epoch and a Debian revision, e.g.
    # 1:45.2+ds-1. This key matches an executable to the package's upstream
    # version; dpkg then compares the full apt package revisions.
    match = re.match(r"^(?:\d+:)?(\d+(?:\.\d+)*)", version)
    if match is None:
        return None
    parts = [int(part) for part in match.group(1).split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def check_for_update(spec: ToolSpec) -> UpdateStatus:
    """Compare the executable version with the package manager candidate."""
    checked = check_tool(spec)
    status = UpdateStatus(spec.name, checked.version, None, False)
    os_info = detect_os()
    if os_info.system == "Windows":
        if spec.choco_package:
            managed_version = _choco_installed_version(spec.choco_package)
            if managed_version is None:
                logger.warning("%s is not confirmed as a Chocolatey package; upgrade skipped", spec.name)
                return status
            if _version_key(managed_version) != (_version_key(checked.version) if checked.version else None):
                logger.warning("%s executable version differs from Chocolatey package; upgrade skipped", spec.name)
                return status
        candidate = _windows_candidate(spec)
        candidate_key = _version_key(candidate) if candidate else None
        installed_key = _version_key(checked.version) if checked.version else None
        if candidate and candidate_key is None:
            logger.warning("Malformed Windows package candidate for %s: %s", spec.name, candidate)
            return status
        status.candidate_version = candidate
        if installed_key is None or candidate_key is None:
            logger.warning("Cannot compare installed and candidate versions for %s", spec.name)
            return status
        status.update_available = candidate_key > installed_key
        return status
    if not is_apt_based(os_info):
        logger.warning("Update checks require an apt-based Linux distribution: %s", os_info.system)
        return status
    if not spec.apt_package:
        logger.warning("No apt package is registered for %s", spec.name)
        return status

    try:
        proc = subprocess.run(
            ["apt-cache", "policy", spec.apt_package],
            capture_output=True, text=True, timeout=10,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.warning("Could not query apt candidate for %s: %s", spec.name, exc)
        return status

    if proc.returncode != 0:
        logger.warning("apt-cache policy failed for %s: %s", spec.name, proc.stderr.strip())
        return status

    # Confirmed against local `apt-cache policy ngspice` output on Ubuntu:
    # `Installed: (none)` and `Candidate: 45.2+ds-1` are separate fields.
    installed_match = re.search(r"^\s*Installed:\s*(\S+)\s*$", proc.stdout or "", re.MULTILINE)
    match = re.search(r"^\s*Candidate:\s*(\S+)\s*$", proc.stdout or "", re.MULTILINE)
    if match is None or installed_match is None:
        logger.warning("Malformed apt-cache policy output for %s: missing Installed or Candidate line", spec.name)
        return status
    installed_package = installed_match.group(1)
    if installed_package == "(none)":
        logger.warning("%s is not installed as an apt package; upgrade skipped", spec.name)
        return status
    candidate = match.group(1)
    if candidate == "(none)":
        logger.info("No apt candidate found for %s", spec.name)
        return status
    installed_key = _version_key(checked.version) if checked.version else None
    candidate_key = _version_key(candidate)
    if candidate_key is None:
        logger.warning("Malformed apt candidate version for %s: %s", spec.name, candidate)
        return status
    status.candidate_version = candidate
    if installed_key is None:
        logger.warning("Cannot compare installed and candidate versions for %s", spec.name)
        return status
    if _version_key(installed_package) != installed_key:
        logger.warning("%s executable version differs from apt package; upgrade skipped", spec.name)
        status.candidate_version = None
        return status
    # dpkg compares full Debian versions, including epochs and package
    # revisions that the executable does not expose.
    try:
        comparison = subprocess.run(
            ["dpkg", "--compare-versions", installed_package, "lt", candidate],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("Could not compare apt package revisions for %s: %s", spec.name, exc)
        status.candidate_version = None
        return status
    if comparison.returncode not in (0, 1):
        logger.warning("dpkg version comparison failed for %s", spec.name)
        status.candidate_version = None
        return status
    status.update_available = comparison.returncode == 0
    return status


def _windows_candidate(spec: ToolSpec) -> Optional[str]:
    """Query a Windows package source; unknown output degrades to None."""
    if spec.choco_package:
        # Chocolatey 2.x documents `choco search --limit-output` as the
        # machine-readable remote query (docs.chocolatey.org/en-us/choco/commands/search/).
        cmd = ["choco", "search", spec.choco_package, "--exact", "--limit-output"]
    elif spec.winget_package:
        # Winget show is documented, but its human-readable output is not a
        # stable machine format. Parse only an English Version line and
        # otherwise report unknown; this needs a real Windows verification.
        cmd = ["winget", "show", "--id", spec.winget_package, "--exact", "--source", "winget", "--locale", "en-US"]
    else:
        logger.warning("No Windows package is registered for %s", spec.name)
        return None
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.warning("Could not query Windows candidate for %s: %s", spec.name, exc)
        return None
    if proc.returncode != 0:
        logger.warning("Windows package query failed for %s: %s", spec.name, proc.stderr.strip())
        return None
    if spec.choco_package:
        for line in proc.stdout.splitlines():
            package, separator, version = line.partition("|")
            if separator and package.casefold() == spec.choco_package.casefold() and version.strip():
                return version.strip()
    else:
        match = re.search(r"^Version:\s*(\S+)\s*$", proc.stdout, re.MULTILINE)
        if match:
            return match.group(1)
    logger.warning("Malformed Windows candidate output for %s", spec.name)
    return None


def _choco_installed_version(package: str) -> Optional[str]:
    # Chocolatey 2.x `choco list --limit-output` uses `package|version` rows:
    # https://docs.chocolatey.org/en-us/guides/upgrading-to-chocolatey-v2-v6/
    try:
        listed = subprocess.run(["choco", "list", "--limit-output"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("Could not list Chocolatey packages: %s", exc)
        return None
    if listed.returncode != 0:
        logger.warning("Chocolatey package list failed: %s", listed.stderr.strip())
        return None
    for line in listed.stdout.splitlines():
        name, separator, version = line.partition("|")
        if separator and name.casefold() == package.casefold() and version.strip():
            return version.strip()
    return None


def install_tool(
    spec: ToolSpec,
    os_info: Optional[OSInfo] = None,
    dry_run: bool = False,
    version: Optional[str] = None,
) -> bool:
    """Install a tool through its OS package manager, optionally pinning a version."""
    os_info = os_info or detect_os()

    if os_info.system == "Windows":
        return _windows_action(spec, "install", dry_run, version)

    if not is_apt_based(os_info):
        logger.error(
            "Automated installation supports apt-based Linux and Windows "
            "(Chocolatey/WinGet). Detected: %s. Install %s manually.",
            os_info.system,
            spec.name,
        )
        return False

    if not spec.apt_package:
        logger.error("No apt package is registered for %s.", spec.name)
        return False

    if version and not re.fullmatch(r"[0-9][A-Za-z0-9.+:~\-]*", version):
        logger.error("Invalid apt package version: %s", version)
        return False
    package = f"{spec.apt_package}={version}" if version else spec.apt_package
    cmd = ["sudo", "apt-get", "install", "-y", package]
    logger.info("Running: %s", " ".join(cmd))
    if dry_run:
        print(f"[dry-run] would run: {' '.join(cmd)}")
        return True

    try:
        result = subprocess.run(cmd)
    except OSError as exc:
        logger.error("Could not install %s: %s", spec.name, exc)
        return False
    if result.returncode != 0:
        return False
    if version is None:
        try:
            verified = subprocess.run(
                ["dpkg-query", "-W", "-f=${Status}", spec.apt_package],
                capture_output=True, text=True, timeout=10,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            logger.error("Could not verify apt package %s: %s", spec.name, exc)
            return False
        if verified.returncode != 0 or verified.stdout.strip() != "install ok installed":
            logger.error("Apt package %s was not confirmed installed", spec.name)
            return False
        return True
    try:
        verified = subprocess.run(
            ["dpkg-query", "-W", "-f=${Version}", spec.apt_package],
            capture_output=True, text=True, timeout=10,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.error("Could not verify installed version of %s: %s", spec.name, exc)
        return False
    if verified.returncode != 0 or verified.stdout.strip() != version:
        logger.error("Installed package version for %s did not match requested %s", spec.name, version)
        return False
    return True


def update_tool(spec: ToolSpec, os_info: Optional[OSInfo] = None, dry_run: bool = False) -> bool:
    """Upgrade an already-installed tool through its OS package manager."""
    os_info = os_info or detect_os()
    if os_info.system == "Windows":
        return _windows_action(spec, "upgrade", dry_run)
    if not is_apt_based(os_info):
        logger.error("Automated updates support apt-based Linux and Windows: %s", os_info.system)
        return False
    if not spec.apt_package:
        logger.error("No apt package is registered for %s.", spec.name)
        return False

    cmd = ["sudo", "apt-get", "install", "--only-upgrade", "-y", spec.apt_package]
    logger.info("Running: %s", " ".join(cmd))
    if dry_run:
        print(f"[dry-run] would run: {' '.join(cmd)}")
        return True
    try:
        result = subprocess.run(cmd)
    except OSError as exc:
        logger.error("Could not update %s: %s", spec.name, exc)
        return False
    return result.returncode == 0


def _windows_action(spec: ToolSpec, action: str, dry_run: bool, version: Optional[str] = None) -> bool:
    """Run Chocolatey or WinGet for a registered Windows package."""
    if version and not re.fullmatch(r"[0-9][A-Za-z0-9.+\-]*", version):
        logger.error("Invalid Windows package version: %s", version)
        return False
    if spec.choco_package:
        cmd = ["choco", action, spec.choco_package, "-y"]
        if version:
            cmd.extend(["--version", version])
    elif spec.winget_package:
        cmd = ["winget", action, "--id", spec.winget_package, "--exact", "--source", "winget",
               "--silent", "--accept-package-agreements", "--accept-source-agreements"]
        if version:
            cmd.extend(["--version", version])
    else:
        logger.error("No Windows package is registered for %s", spec.name)
        return False
    logger.info("Running: %s", " ".join(cmd))
    if dry_run:
        print(f"[dry-run] would run: {' '.join(cmd)}")
        return True
    try:
        proc = subprocess.run(cmd)
    except OSError as exc:
        logger.error("Could not %s %s: %s", action, spec.name, exc)
        return False
    if proc.returncode != 0:
        return False
    if not version:
        if spec.choco_package:
            if _choco_installed_version(spec.choco_package) is None:
                logger.error("Chocolatey package %s was not confirmed installed", spec.name)
                return False
        elif not check_tool(spec).installed:
            logger.error("WinGet tool %s was not found after %s", spec.name, action)
            return False
        return True
    if spec.choco_package:
        actual = _choco_installed_version(spec.choco_package)
        if actual != version:
            logger.error("Installed Chocolatey version for %s did not match requested %s", spec.name, version)
            return False
        return True
    checked = check_tool(spec)
    actual_key = _version_key(checked.version) if checked.version else None
    requested_key = _version_key(version)
    if actual_key != requested_key:
        logger.error("Could not verify requested WinGet version for %s", spec.name)
        return False
    return True
