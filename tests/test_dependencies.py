import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from esim_tool_manager import dependencies
from esim_tool_manager.installer import CheckResult
from esim_tool_manager.registry import TOOLS
from esim_tool_manager.system import OSInfo


APT_OS = OSInfo(system="Linux", distro_id="ubuntu", distro_version="24.04")
NGSPICE = TOOLS[0]
PRESENT = CheckResult("ngspice", True, "42.0", "/usr/bin/ngspice")


def test_missing_executable_needs_no_package_queries(monkeypatch):
    run = Mock()
    monkeypatch.setattr(dependencies.subprocess, "run", run)
    result = dependencies.check_dependencies(NGSPICE, CheckResult("ngspice", False, None, None), APT_OS)
    assert result.status == "missing"
    run.assert_not_called()


def test_missing_iverilog_runtime_command_is_reported(monkeypatch):
    iverilog = next(spec for spec in TOOLS if spec.name == "iverilog")
    checked = CheckResult("iverilog", True, "12.0", "/usr/bin/iverilog")
    monkeypatch.setattr(dependencies.shutil, "which", lambda command: None)
    monkeypatch.setattr(dependencies, "_installed_package", lambda package: False)
    monkeypatch.setattr(dependencies, "_run_query", lambda cmd: subprocess.CompletedProcess(cmd, 0, "", ""))
    result = dependencies.check_dependencies(iverilog, checked, APT_OS)
    assert result.status == "missing"
    assert result.missing_commands == ["vvp"]


def test_iverilog_companion_dynamic_libraries_are_checked(monkeypatch):
    iverilog = next(spec for spec in TOOLS if spec.name == "iverilog")
    checked = CheckResult("iverilog", True, "12.0", "/usr/bin/iverilog")
    monkeypatch.setattr(dependencies.shutil, "which", lambda command: "/usr/bin/vvp")
    monkeypatch.setattr(dependencies, "_installed_package", lambda package: True)
    calls = []

    def query(cmd):
        calls.append(cmd)
        if cmd[0] == "apt-cache":
            return subprocess.CompletedProcess(cmd, 0, "iverilog\n  Depends: libc6\n", "")
        output = "libvvp.so => not found\n" if cmd[-1] == "/usr/bin/vvp" else "libc.so.6 => /lib/libc.so.6\n"
        return subprocess.CompletedProcess(cmd, 0, output, "")

    monkeypatch.setattr(dependencies, "_run_query", query)
    result = dependencies.check_dependencies(iverilog, checked, APT_OS)
    assert result.missing_libraries == ["libvvp.so"]
    assert ["ldd", "/usr/bin/vvp"] in calls


def test_version_below_explicit_minimum_is_incompatible(monkeypatch):
    monkeypatch.setattr(dependencies, "_installed_package", lambda package: True)
    monkeypatch.setattr(dependencies, "_run_query", lambda cmd: subprocess.CompletedProcess(cmd, 0, "ngspice\n", ""))
    result = dependencies.check_dependencies(NGSPICE, PRESENT, APT_OS, minimum_version="45")
    assert result.status == "incompatible"
    assert result.incompatible_version


def test_direct_apt_dependencies_report_missing_and_alternatives(monkeypatch):
    installed = {"ngspice": True, "libc6": True, "libfoo": False, "libbar": True, "libmissing": False}
    monkeypatch.setattr(dependencies, "_installed_package", lambda package: installed[package])
    output = "ngspice\n  Depends: libc6\n |Depends: libfoo\n  Depends: libbar\n  Depends: libmissing\n"
    monkeypatch.setattr(dependencies, "_run_query", lambda cmd: subprocess.CompletedProcess(
        cmd, 0, "Reverse Provides:\n" if cmd[:2] == ["apt-cache", "showpkg"] else output, ""))
    result = dependencies.check_dependencies(NGSPICE, PRESENT, APT_OS)
    assert result.status == "missing"
    assert result.missing_packages == ["libmissing"]


def test_real_apt_depends_shape_ignores_suggests_and_preserves_groups():
    output = (
        "ngspice\n"
        "  Depends: libc6\n"
        "  Depends: libfontconfig1\n"
        "  Depends: libgcc-s1\n"
        "  Suggests: ngspice-doc\n"
    )
    assert dependencies._dependency_groups(output) == [["libc6"], ["libfontconfig1"], ["libgcc-s1"]]


def test_transitive_apt_dependency_is_reported(monkeypatch):
    states = {"ngspice": True, "libdirect": True, "libtransitive": False}
    monkeypatch.setattr(dependencies, "_installed_package", lambda package: states[package])
    calls = []

    def query(cmd):
        calls.append(cmd)
        if cmd[:2] == ["apt-cache", "showpkg"]:
            return subprocess.CompletedProcess(cmd, 0, "Reverse Provides:\n", "")
        if cmd[0] == "apt-cache":
            return subprocess.CompletedProcess(cmd, 0, "ngspice\n  Depends: libdirect\nlibdirect\n  Depends: libtransitive\n", "")
        return subprocess.CompletedProcess(cmd, 0, "libc.so.6 => /lib/libc.so.6", "")

    monkeypatch.setattr(dependencies, "_run_query", query)
    result = dependencies.check_dependencies(NGSPICE, PRESENT, APT_OS)
    assert result.status == "missing"
    assert result.missing_packages == ["libtransitive"]
    assert ["apt-cache", "depends", "--recurse", "--important", "ngspice"] in calls


def test_installed_provider_satisfies_virtualized_apt_dependency(monkeypatch):
    installed = {"ngspice": True, "lsb-base": False, "sysvinit-utils": True}
    monkeypatch.setattr(dependencies, "_installed_package", lambda package: installed[package])

    def query(cmd):
        if cmd[:2] == ["apt-cache", "showpkg"]:
            return subprocess.CompletedProcess(cmd, 0, "Reverse Provides:\nsysvinit-utils 3.15-5ubuntu1 (= 11.1.0)\n", "")
        if cmd[0] == "apt-cache":
            return subprocess.CompletedProcess(cmd, 0, "ngspice\n  Depends: lsb-base\n", "")
        return subprocess.CompletedProcess(cmd, 0, "libc.so.6 => /lib/libc.so.6\n", "")

    monkeypatch.setattr(dependencies, "_run_query", query)
    result = dependencies.check_dependencies(NGSPICE, PRESENT, APT_OS)
    assert result.status == "ok"
    assert result.missing_packages == []


def test_missing_dynamic_library_is_reported(monkeypatch):
    monkeypatch.setattr(dependencies, "_installed_package", lambda package: True)

    def query(cmd):
        output = "ngspice\n  Depends: libc6\n" if cmd[0] == "apt-cache" else "libmissing.so.1 => not found\nlibc.so.6 => /lib/libc.so.6\n"
        return subprocess.CompletedProcess(cmd, 0, output, "")

    monkeypatch.setattr(dependencies, "_run_query", query)
    result = dependencies.check_dependencies(NGSPICE, PRESENT, APT_OS)
    assert result.status == "missing"
    assert result.missing_libraries == ["libmissing.so.1"]


def test_inconclusive_runtime_inspection_is_unknown(monkeypatch):
    monkeypatch.setattr(dependencies, "_installed_package", lambda package: True)

    def query(cmd):
        if cmd[0] == "apt-cache":
            return subprocess.CompletedProcess(cmd, 0, "ngspice\n  Depends: libc6\n", "")
        return subprocess.CompletedProcess(cmd, 1, "", "not a dynamic executable")

    monkeypatch.setattr(dependencies, "_run_query", query)
    assert dependencies.check_dependencies(NGSPICE, PRESENT, APT_OS).status == "unknown"


def test_virtual_dependency_is_unknown_not_false_missing(monkeypatch):
    monkeypatch.setattr(dependencies, "_installed_package", lambda package: True)
    monkeypatch.setattr(dependencies, "_run_query", lambda cmd: subprocess.CompletedProcess(cmd, 0, "ngspice\n  Depends: <virtual-provider>\n", ""))
    result = dependencies.check_dependencies(NGSPICE, PRESENT, APT_OS)
    assert result.status == "unknown"
    assert result.missing_packages == []


def test_unmanaged_tool_is_unknown_not_missing_dependency(monkeypatch):
    monkeypatch.setattr(dependencies, "_installed_package", lambda package: False)
    monkeypatch.setattr(dependencies, "_run_query", lambda cmd: subprocess.CompletedProcess(cmd, 0, "", ""))
    result = dependencies.check_dependencies(NGSPICE, PRESENT, APT_OS)
    assert result.status == "unknown"
    assert result.missing_packages == []


def test_unmanaged_tool_still_reports_incompatible_version(monkeypatch):
    monkeypatch.setattr(dependencies, "_installed_package", lambda package: False)
    monkeypatch.setattr(dependencies, "_run_query", lambda cmd: subprocess.CompletedProcess(cmd, 0, "", ""))
    result = dependencies.check_dependencies(NGSPICE, PRESENT, APT_OS, minimum_version="45")
    assert result.status == "incompatible"
    assert "below required 45" in result.detail
    assert "externally managed" in result.detail


def test_unmanaged_linux_tool_still_checks_runtime_libraries(monkeypatch):
    monkeypatch.setattr(dependencies, "_installed_package", lambda package: False)
    monkeypatch.setattr(dependencies, "_run_query", lambda cmd: subprocess.CompletedProcess(cmd, 0, "libcustom.so => not found", ""))
    result = dependencies.check_dependencies(NGSPICE, PRESENT, APT_OS)
    assert result.status == "missing"
    assert result.missing_libraries == ["libcustom.so"]


def test_malformed_dpkg_status_is_unknown(monkeypatch):
    monkeypatch.setattr(dependencies, "_run_query", lambda cmd: subprocess.CompletedProcess(cmd, 0, "nonsense", ""))
    assert dependencies._installed_package("libc6") is None


def test_repair_missing_package_dry_run_never_calls_subprocess(monkeypatch, capsys):
    run = Mock()
    monkeypatch.setattr(dependencies.subprocess, "run", run)
    result = dependencies.DependencyCheck("ngspice", True, "42", ["libmissing"], status="missing")
    assert dependencies.repair_dependencies(result, APT_OS, dry_run=True)
    assert "sudo apt-get install -y libmissing" in capsys.readouterr().out
    run.assert_not_called()


def test_repair_missing_package_runs_apt(monkeypatch):
    run = Mock(return_value=subprocess.CompletedProcess([], 0))
    monkeypatch.setattr(dependencies.subprocess, "run", run)
    result = dependencies.DependencyCheck("ngspice", True, "42", ["libmissing"], status="missing")
    assert dependencies.repair_dependencies(result, APT_OS)
    run.assert_called_once_with(["sudo", "apt-get", "install", "-y", "libmissing"])


def test_repair_does_not_guess_alternative(monkeypatch):
    run = Mock()
    monkeypatch.setattr(dependencies.subprocess, "run", run)
    result = dependencies.DependencyCheck("ngspice", True, "42", ["libfoo | libbar"], status="missing")
    assert not dependencies.repair_dependencies(result, APT_OS)
    run.assert_not_called()


def test_repair_rejects_non_apt_platform(monkeypatch):
    run = Mock()
    monkeypatch.setattr(dependencies.subprocess, "run", run)
    result = dependencies.DependencyCheck("ngspice", True, "42", ["libmissing"], status="missing")
    assert not dependencies.repair_dependencies(result, OSInfo(system="Windows"))
    run.assert_not_called()
