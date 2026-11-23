"""Check registered tools, apt dependency trees, and dynamic libraries.

This is a best-effort audit of package and ELF runtime dependencies. Plugins,
optional components, and libraries loaded only during a specific simulation
cannot be proven healthy without running that workload.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Optional

from .installer import CheckResult, _version_key, check_tool
from .registry import ToolSpec
from .system import OSInfo, detect_os, is_apt_based

logger = logging.getLogger("esim_tool_manager")


@dataclass
class DependencyCheck:
    tool: str
    installed: bool
    version: Optional[str]
    missing_packages: list[str] = field(default_factory=list)
    incompatible_version: bool = False
    status: str = "unknown"
    detail: str = ""
    missing_libraries: list[str] = field(default_factory=list)
    missing_commands: list[str] = field(default_factory=list)


def _add_detail(result: DependencyCheck, detail: str) -> None:
    result.detail = f"{result.detail}; {detail}" if result.detail else detail


def _run_query(cmd: list[str]) -> Optional[subprocess.CompletedProcess[str]]:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("Dependency query failed for %s: %s", cmd, exc)
        return None


def _installed_package(package: str) -> Optional[bool]:
    result = _run_query(["dpkg-query", "-W", "-f=${Status}", package])
    if result is None:
        return None
    if result.returncode != 0:
        return False
    status = result.stdout.strip()
    if status == "install ok installed":
        return True
    if status.startswith(("deinstall ", "purge ", "unknown ", "install ok unpacked")):
        return False
    logger.warning("Malformed dpkg-query status for %s: %s", package, status)
    return None


def _dependency_groups(output: str) -> list[list[str]]:
    """Parse apt-cache depends --recurse, preserving alternative groups."""
    groups: list[list[str]] = []
    alternatives: list[str] = []
    for line in output.splitlines():
        if line and not line[0].isspace():
            if alternatives:
                groups.append(alternatives)
                alternatives = []
            continue
        match = re.match(r"^\s*(\|?)(?:PreDepends|Depends):\s*(\S+)", line)
        if match is None:
            continue
        alternate, package = match.groups()
        alternatives.append(package)
        if not alternate:
            groups.append(alternatives)
            alternatives = []
    if alternatives:
        groups.append(alternatives)
    return groups


def _missing_dynamic_libraries(output: str) -> list[str]:
    """Extract unresolved shared objects from ldd output."""
    missing = []
    for line in output.splitlines():
        match = re.match(r"^\s*(\S+)\s+=>\s+not found\s*$", line)
        if match:
            missing.append(match.group(1))
    return missing


def _installed_provider(package: str, states: dict[str, Optional[bool]]) -> Optional[bool]:
    """Check apt's reverse providers for a virtual or replaced package name."""
    query = _run_query(["apt-cache", "showpkg", package.strip("<>")])
    if query is None or query.returncode != 0:
        return None
    _, separator, providers = query.stdout.partition("Reverse Provides:")
    if not separator:
        logger.warning("Could not parse apt providers for %s", package)
        return None
    for line in providers.splitlines():
        match = re.match(r"^\s*(\S+)\s+", line)
        if match is None:
            continue
        provider = match.group(1)
        if provider not in states:
            states[provider] = _installed_package(provider)
        if states[provider] is True:
            return True
    return False


def check_dependencies(
    spec: ToolSpec,
    checked: Optional[CheckResult] = None,
    os_info: Optional[OSInfo] = None,
    minimum_version: Optional[str] = None,
) -> DependencyCheck:
    """Inspect tool presence, minimum, apt dependency tree, and ELF links."""
    checked = checked or check_tool(spec)
    result = DependencyCheck(spec.name, checked.installed, checked.version)
    if not checked.installed:
        result.status = "missing"
        result.detail = "Executable not found on PATH"
        return result

    minimum = minimum_version or spec.min_version
    if minimum:
        actual = _version_key(checked.version) if checked.version else None
        required = _version_key(minimum)
        if actual is None or required is None:
            result.status = "unknown"
            result.detail = "Could not compare tool version with required minimum"
            return result
        if actual < required:
            result.incompatible_version = True
            result.detail = f"Version {checked.version} is below required {minimum}"

    companion_paths = {command: shutil.which(command) for command in spec.runtime_commands}
    result.missing_commands = [command for command, path in companion_paths.items() if path is None]
    if result.missing_commands:
        _add_detail(result, "Required companion commands are not on PATH")

    os_info = os_info or detect_os()
    runtime_unknown = False
    if os_info.system == "Linux":
        runtime_paths = [checked.executable_path] if checked.executable_path else []
        runtime_paths.extend(path for path in companion_paths.values() if path)
        if not runtime_paths:
            runtime_unknown = True
            _add_detail(result, "Executable path unavailable for runtime inspection")
        for path in runtime_paths:
            runtime = _run_query(["ldd", path])
            if runtime is None:
                runtime_unknown = True
                _add_detail(result, f"Could not inspect dynamic libraries for {path}")
                continue
            for library in _missing_dynamic_libraries((runtime.stdout or "") + (runtime.stderr or "")):
                if library not in result.missing_libraries:
                    result.missing_libraries.append(library)
            if runtime.returncode != 0 and not result.missing_libraries:
                runtime_unknown = True
                _add_detail(result, f"Dynamic library inspection was inconclusive for {path}")

    missing_runtime = bool(result.missing_commands or result.missing_libraries)
    if not is_apt_based(os_info):
        result.status = "missing" if missing_runtime else ("incompatible" if result.incompatible_version else "unknown")
        _add_detail(result, "OS package dependencies cannot be checked on this platform")
        return result
    if not spec.apt_package:
        result.status = "missing" if missing_runtime else ("incompatible" if result.incompatible_version else "unknown")
        _add_detail(result, "No apt package is registered")
        return result
    managed = _installed_package(spec.apt_package)
    if managed is not True:
        result.status = "missing" if missing_runtime else ("incompatible" if result.incompatible_version else "unknown")
        _add_detail(result, "Apt package is not confirmed installed; tool may be externally managed")
        return result

    unknown = runtime_unknown
    depends = _run_query(["apt-cache", "depends", "--recurse", "--important", spec.apt_package])
    if depends is None or depends.returncode != 0:
        unknown = True
        _add_detail(result, "Could not query transitive apt dependencies")
    else:
        package_states: dict[str, Optional[bool]] = {}
        for group in _dependency_groups(depends.stdout):
            states = []
            for package in group:
                if not package.startswith("<"):
                    if package not in package_states:
                        package_states[package] = _installed_package(package)
                    states.append(package_states[package])
                    if package_states[package] is True:
                        continue
                states.append(_installed_provider(package, package_states))
            if True in states:
                continue
            if not states or None in states or any(pkg.startswith("<") for pkg in group):
                unknown = True
                continue
            missing_group = " | ".join(group)
            if missing_group not in result.missing_packages:
                result.missing_packages.append(missing_group)

    if result.missing_packages or result.missing_libraries or result.missing_commands:
        result.status = "missing"
        if result.missing_packages:
            _add_detail(result, "Required apt package dependencies are not installed")
        if result.missing_libraries:
            _add_detail(result, "Required dynamic libraries could not be resolved")
    elif result.incompatible_version:
        result.status = "incompatible"
    elif unknown:
        result.status = "unknown"
        _add_detail(result, "Some package or runtime dependencies could not be resolved")
    else:
        result.status = "ok"
    return result


def repair_dependencies(
    result: DependencyCheck,
    os_info: Optional[OSInfo] = None,
    dry_run: bool = False,
) -> bool:
    """Install explicitly missing apt packages; leave alternatives for review."""
    os_info = os_info or detect_os()
    if not is_apt_based(os_info):
        logger.error("Automatic dependency repair requires apt-based Linux")
        return False
    if not result.missing_packages:
        return True
    if any(" | " in package or package.startswith("<") for package in result.missing_packages):
        logger.error("Cannot choose an apt dependency alternative automatically for %s", result.tool)
        return False
    cmd = ["sudo", "apt-get", "install", "-y", *result.missing_packages]
    logger.info("Running: %s", " ".join(cmd))
    if dry_run:
        print(f"[dry-run] would run: {' '.join(cmd)}")
        return True
    try:
        proc = subprocess.run(cmd)
    except OSError as exc:
        logger.error("Could not repair dependencies for %s: %s", result.tool, exc)
        return False
    return proc.returncode == 0
