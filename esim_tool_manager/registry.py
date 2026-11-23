"""
Registry of external tools that eSim depends on.

Each ToolSpec describes executable detection, version parsing, and package
IDs for supported Linux and Windows package managers. Windows package
paths have mocked tests only and need real-machine verification.

This is a focused registry for four external executables: ngspice, KiCad,
GHDL, and Icarus Verilog. Python libraries, project-specific PDKs, and eSim's
own internal configuration are outside this prototype.
"""

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class ToolSpec:
    name: str
    check_cmd: List[str]          # command run to see if the tool exists and get its version string
    version_regex: str            # regex with one capture group for the version number
    apt_package: Optional[str]    # apt package name used to install/upgrade on Debian/Ubuntu
    min_version: Optional[str] = None
    notes: str = ""
    choco_package: Optional[str] = None
    winget_package: Optional[str] = None
    runtime_commands: tuple[str, ...] = ()


# Chocolatey package pages confirm ngspice, kicad, and iverilog at
# https://community.chocolatey.org/packages; GHDL's WinGet ID still needs
# real Windows verification. Package sources can change after this build.
TOOLS: List[ToolSpec] = [
    ToolSpec(
        name="ngspice",
        check_cmd=["ngspice", "-v"],
        version_regex=r"ngspice-(\d+(?:\.\d+)?)",
        apt_package="ngspice",
        choco_package="ngspice",
        notes="Core SPICE simulation engine eSim drives for analog/mixed-signal simulation.",
    ),
    ToolSpec(
        name="kicad",
        check_cmd=["kicad-cli", "version"],
        version_regex=r"(\d+\.\d+(?:\.\d+)?)",
        apt_package="kicad",
        choco_package="kicad",
        notes=(
            "Schematic/PCB editor eSim wraps. On some Ubuntu releases the apt "
            "package lags or is unavailable; see known_issues.py for the "
            "Ubuntu 25.04 KiCad-PPA case this tool checks for."
        ),
    ),
    ToolSpec(
        name="ghdl",
        check_cmd=["ghdl", "--version"],
        version_regex=r"GHDL\s+(\d+\.\d+(?:\.\d+)?)",
        apt_package="ghdl",
        winget_package="ghdl.ghdl.ucrt64.mcode",
        notes="VHDL simulator used by eSim's NGHDL mixed-signal/digital flow.",
    ),
    ToolSpec(
        name="iverilog",
        check_cmd=["iverilog", "-V"],
        version_regex=r"Icarus Verilog version (\d+(?:\.\d+)*)",
        apt_package="iverilog",
        choco_package="iverilog",
        runtime_commands=("vvp",),
        notes="Verilog simulator used for eSim 2.6's Verilog co-simulation with ngspice.",
    ),
]
