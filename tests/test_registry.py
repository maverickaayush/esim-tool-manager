import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from esim_tool_manager.known_issues import applicable_issues
from esim_tool_manager.registry import TOOLS
from esim_tool_manager.system import OSInfo


def test_registry_has_required_tools():
    names = {t.name for t in TOOLS}
    assert {"ngspice", "kicad", "ghdl", "iverilog"} <= names


def test_every_tool_has_a_compiled_version_regex():
    for spec in TOOLS:
        # Must compile, and must have at least one capture group.
        pattern = re.compile(spec.version_regex)
        assert pattern.groups >= 1


def test_known_issues_do_not_apply_on_ubuntu_2404():
    info = OSInfo(system="Linux", distro_id="ubuntu", distro_version="24.04")
    assert applicable_issues(info) == []


def test_known_issues_apply_on_ubuntu_2504():
    info = OSInfo(system="Linux", distro_id="ubuntu", distro_version="25.04")
    issues = applicable_issues(info)
    assert len(issues) == 3
    assert {i.issue_id for i in issues} == {
        "kicad-ppa-2504",
        "kicad-library-asset-missing",
        "llvm-toolchain-mismatch",
    }


def test_known_issues_do_not_apply_on_non_ubuntu():
    info = OSInfo(system="Linux", distro_id="fedora", distro_version="40")
    assert applicable_issues(info) == []
