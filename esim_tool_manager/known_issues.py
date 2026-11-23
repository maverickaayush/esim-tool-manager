"""
Known compatibility issues for eSim's external tool stack.

Ubuntu 25.04 ("Plucky Puffin") shipped after eSim 2.5's installer was
written, and several Ubuntu/FOSSEE contributors have independently
documented packaging gaps this causes (see the FOSSEE/eSim GitHub
"installers" branch, e.g. pull requests covering KiCad-PPA failures,
a missing kicadLibrary.tar.xz asset, and LLVM/toolchain version
mismatches during `install-eSim.sh`). This module does not claim to
have discovered those issues first; it encodes them as *detectable,
automated checks* so the Tool Manager can warn a user before they hit
the same wall blind, and suggest a remediation path. Treat the
`remediation` text as a starting point to verify against the current
apt/snap state of your own system, not a guaranteed fix.
"""

from dataclasses import dataclass
from typing import Callable, List, Optional

from .system import OSInfo


@dataclass
class KnownIssue:
    issue_id: str
    title: str
    applies_to: Callable[[OSInfo], bool]
    description: str
    remediation: str


def _is_ubuntu_2504_or_later(info: OSInfo) -> bool:
    if info.system != "Linux" or info.distro_id != "ubuntu":
        return False
    try:
        return float(info.distro_version or "0") >= 25.04
    except ValueError:
        return False


KNOWN_ISSUES: List[KnownIssue] = [
    KnownIssue(
        issue_id="kicad-ppa-2504",
        title="KiCad apt/PPA package may fail to resolve on Ubuntu 25.04+",
        applies_to=_is_ubuntu_2504_or_later,
        description=(
            "eSim 2.5's installer expects a KiCad PPA that, on some mirrors, "
            "does not yet publish packages for Ubuntu 25.04's codename, "
            "causing `apt update`/`apt install kicad` to fail inside "
            "install-eSim.sh."
        ),
        remediation=(
            "Check `apt-cache policy kicad` first. If no candidate is found, "
            "prefer the KiCad snap (`sudo snap install kicad`) or the "
            "official KiCad .deb for a supported release. Verify that "
            "`kicad-cli` is on PATH before retrying eSim's installer; do not "
            "assume an undocumented eSim path-setting format."
        ),
    ),
    KnownIssue(
        issue_id="kicad-library-asset-missing",
        title="kicadLibrary.tar.xz asset may be unavailable",
        applies_to=_is_ubuntu_2504_or_later,
        description=(
            "Some eSim 2.5 installer runs on newer Ubuntu releases fail "
            "part-way through because a bundled kicadLibrary.tar.xz asset "
            "the script expects is missing or has moved."
        ),
        remediation=(
            "Check the eSim GitHub releases page for the current library "
            "archive location for your eSim version before assuming the "
            "install is broken; re-point the installer script's download "
            "URL if it has moved rather than skipping the library entirely."
        ),
    ),
    KnownIssue(
        issue_id="llvm-toolchain-mismatch",
        title="LLVM/toolchain version mismatch during install",
        applies_to=_is_ubuntu_2504_or_later,
        description=(
            "FOSSEE's own task description flags this directly: newer Ubuntu "
            "releases can ship a default LLVM/toolchain version newer than "
            "what install-eSim.sh's dependency pins expect, which can stall "
            "the build step for tools compiled from source."
        ),
        remediation=(
            "Pin an explicit LLVM version with `update-alternatives` rather "
            "than relying on the distro default, and confirm the pinned "
            "version matches what the specific eSim release was tested "
            "against before re-running the installer."
        ),
    ),
]


def applicable_issues(info: OSInfo) -> List[KnownIssue]:
    return [issue for issue in KNOWN_ISSUES if issue.applies_to(info)]
