import logging
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from esim_tool_manager import installer
from esim_tool_manager.registry import TOOLS, ToolSpec
from esim_tool_manager.system import OSInfo


APT_OS = OSInfo(system="Linux", distro_id="ubuntu", distro_version="24.04")
OTHER_OS = OSInfo(system="Darwin")
WINDOWS_OS = OSInfo(system="Windows")
NGSPICE = TOOLS[0]


@pytest.fixture(autouse=True)
def isolated_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))


def _mock_version_and_policy(monkeypatch, binary_version, policy_output, policy_code=0, compare_code=0):
    monkeypatch.setattr(installer, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(installer.shutil, "which", lambda name: f"/usr/bin/{name}")
    if "Installed:" not in policy_output:
        policy_output = f"  Installed: {binary_version}+ds-1\n" + policy_output
    run = Mock(side_effect=[
        subprocess.CompletedProcess(NGSPICE.check_cmd, 0, f"ngspice-{binary_version}\n", ""),
        subprocess.CompletedProcess(["apt-cache", "policy", NGSPICE.apt_package], policy_code, policy_output, ""),
        subprocess.CompletedProcess(["dpkg", "--compare-versions"], compare_code, "", ""),
    ])
    monkeypatch.setattr(installer.subprocess, "run", run)
    return run


def test_check_tool_missing_binary_does_not_run_subprocess(monkeypatch):
    monkeypatch.setattr(installer.shutil, "which", lambda name: None)
    run = Mock()
    monkeypatch.setattr(installer.subprocess, "run", run)
    result = installer.check_tool(NGSPICE)
    assert (result.installed, result.version, result.executable_path) == (False, None, None)
    run.assert_not_called()


def test_check_tool_prefers_configured_executable(monkeypatch, tmp_path):
    from esim_tool_manager.config import set_tool_preference

    executable = tmp_path / "ngspice"
    executable.write_text("placeholder")
    os.chmod(executable, 0o700)
    set_tool_preference("ngspice", str(executable))
    monkeypatch.setattr(installer.shutil, "which", lambda name: "/usr/bin/ngspice")
    run = Mock(return_value=subprocess.CompletedProcess([], 0, "ngspice-45.2", ""))
    monkeypatch.setattr(installer.subprocess, "run", run)
    result = installer.check_tool(NGSPICE)
    assert result.executable_path == str(executable)
    assert run.call_args.args[0] == [str(executable), "-v"]


def test_invalid_configured_executable_falls_back_to_path(monkeypatch, tmp_path):
    from esim_tool_manager.config import set_tool_preference

    set_tool_preference("ngspice", str(tmp_path / "missing"))
    monkeypatch.setattr(installer.shutil, "which", lambda name: "/usr/bin/ngspice")
    monkeypatch.setattr(installer.subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, "ngspice-45.2", ""))
    assert installer.check_tool(NGSPICE).executable_path == "/usr/bin/ngspice"


def test_check_tool_parses_stderr_version(monkeypatch):
    monkeypatch.setattr(installer.shutil, "which", lambda name: "/usr/bin/ngspice")
    monkeypatch.setattr(installer.subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, "", "ngspice-42.0\n"))
    assert installer.check_tool(NGSPICE).version == "42.0"


def test_check_tool_malformed_version_logs_warning(monkeypatch, caplog):
    monkeypatch.setattr(installer.shutil, "which", lambda name: "/usr/bin/ngspice")
    monkeypatch.setattr(installer.subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, "unrecognized output", ""))
    with caplog.at_level(logging.WARNING):
        result = installer.check_tool(NGSPICE)
    assert result.installed and result.version is None
    assert "Could not parse ngspice version" in caplog.text


def test_nonzero_version_command_does_not_report_a_version(monkeypatch):
    monkeypatch.setattr(installer.shutil, "which", lambda name: "/usr/bin/ngspice")
    monkeypatch.setattr(installer.subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1, "ngspice-45.2", "error"))
    result = installer.check_tool(NGSPICE)
    assert result.installed and result.version is None


def test_check_all_checks_each_registered_tool(monkeypatch):
    monkeypatch.setattr(installer, "check_tool", lambda spec: installer.CheckResult(spec.name, True, "1.0", "/bin/tool"))
    assert [r.tool for r in installer.check_all()] == [spec.name for spec in TOOLS]


def test_install_dry_run_and_platform_guard(monkeypatch, capsys):
    run = Mock()
    monkeypatch.setattr(installer.subprocess, "run", run)
    assert installer.install_tool(NGSPICE, APT_OS, dry_run=True)
    assert "sudo apt-get install -y ngspice" in capsys.readouterr().out
    assert not installer.install_tool(NGSPICE, OTHER_OS)
    run.assert_not_called()


def test_install_runs_apt_and_reports_failure(monkeypatch):
    run = Mock(return_value=SimpleNamespace(returncode=100))
    monkeypatch.setattr(installer.subprocess, "run", run)
    assert not installer.install_tool(NGSPICE, APT_OS)
    run.assert_called_once_with(["sudo", "apt-get", "install", "-y", "ngspice"])


def test_install_process_error_returns_failure(monkeypatch):
    monkeypatch.setattr(installer.subprocess, "run", Mock(side_effect=OSError("missing sudo")))
    assert not installer.install_tool(NGSPICE, APT_OS)


def test_install_exact_version_verifies_dpkg_package_version(monkeypatch):
    run = Mock(side_effect=[
        SimpleNamespace(returncode=0),
        subprocess.CompletedProcess(["dpkg-query"], 0, "42.0+ds-1", ""),
    ])
    monkeypatch.setattr(installer.subprocess, "run", run)
    assert installer.install_tool(NGSPICE, APT_OS, version="42.0+ds-1")
    assert run.call_args_list[0].args[0] == ["sudo", "apt-get", "install", "-y", "ngspice=42.0+ds-1"]
    assert run.call_args_list[1].args[0] == ["dpkg-query", "-W", "-f=${Version}", "ngspice"]


def test_install_exact_version_detects_mismatch(monkeypatch):
    run = Mock(side_effect=[
        SimpleNamespace(returncode=0),
        subprocess.CompletedProcess(["dpkg-query"], 0, "41.0", ""),
    ])
    monkeypatch.setattr(installer.subprocess, "run", run)
    assert not installer.install_tool(NGSPICE, APT_OS, version="42.0")


def test_install_rejects_invalid_version_without_running(monkeypatch):
    run = Mock()
    monkeypatch.setattr(installer.subprocess, "run", run)
    assert not installer.install_tool(NGSPICE, APT_OS, version="42;rm -rf /")
    run.assert_not_called()


def test_unpinned_install_confirms_apt_package(monkeypatch):
    run = Mock(side_effect=[
        SimpleNamespace(returncode=0),
        subprocess.CompletedProcess(["dpkg-query"], 0, "install ok installed", ""),
    ])
    monkeypatch.setattr(installer.subprocess, "run", run)
    assert installer.install_tool(NGSPICE, APT_OS)
    assert run.call_args_list[1].args[0] == ["dpkg-query", "-W", "-f=${Status}", "ngspice"]


def test_unpinned_install_fails_when_apt_package_not_confirmed(monkeypatch):
    monkeypatch.setattr(installer.subprocess, "run", Mock(side_effect=[
        SimpleNamespace(returncode=0),
        subprocess.CompletedProcess(["dpkg-query"], 1, "", "not found"),
    ]))
    assert not installer.install_tool(NGSPICE, APT_OS)


def test_update_available_from_real_apt_policy_shape(monkeypatch):
    policy = "ngspice:\n  Installed: 42.0+ds-1\n  Candidate: 45.2+ds-1\n  Version table:\n     45.2+ds-1 500\n"
    run = _mock_version_and_policy(monkeypatch, "42.0", policy)
    status = installer.check_for_update(NGSPICE)
    assert status == installer.UpdateStatus("ngspice", "42.0", "45.2+ds-1", True)
    assert run.call_args_list[1].args[0] == ["apt-cache", "policy", "ngspice"]


def test_already_up_to_date_ignores_package_revision(monkeypatch):
    _mock_version_and_policy(monkeypatch, "45.2", "ngspice:\n  Candidate: 45.2+ds-1\n", compare_code=1)
    status = installer.check_for_update(NGSPICE)
    assert status.candidate_version == "45.2+ds-1"
    assert not status.update_available


def test_package_not_found(monkeypatch):
    _mock_version_and_policy(monkeypatch, "42.0", "ngspice:\n  Installed: (none)\n  Candidate: (none)\n")
    assert installer.check_for_update(NGSPICE).candidate_version is None


def test_malformed_policy_logs_warning(monkeypatch, caplog):
    _mock_version_and_policy(monkeypatch, "42.0", "unexpected output")
    with caplog.at_level(logging.WARNING):
        status = installer.check_for_update(NGSPICE)
    assert not status.update_available
    assert status.candidate_version is None
    assert "missing Installed or Candidate line" in caplog.text


def test_bad_candidate_version_logs_warning(monkeypatch, caplog):
    _mock_version_and_policy(monkeypatch, "42.0", "ngspice:\n  Candidate: unknown\n")
    with caplog.at_level(logging.WARNING):
        status = installer.check_for_update(NGSPICE)
    assert status.candidate_version is None
    assert not status.update_available
    assert "Malformed apt candidate version" in caplog.text


def test_policy_command_failure_degrades_gracefully(monkeypatch, caplog):
    _mock_version_and_policy(monkeypatch, "42.0", "", policy_code=100)
    with caplog.at_level(logging.WARNING):
        status = installer.check_for_update(NGSPICE)
    assert status.candidate_version is None
    assert "apt-cache policy failed" in caplog.text


def test_missing_binary_with_candidate_does_not_claim_update(monkeypatch):
    monkeypatch.setattr(installer, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(installer.shutil, "which", lambda name: None)
    monkeypatch.setattr(installer.subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, "ngspice:\n  Installed: (none)\n  Candidate: 45.2+ds-1\n", ""))
    status = installer.check_for_update(NGSPICE)
    assert status.installed_version is None
    assert status.candidate_version is None
    assert not status.update_available


def test_apt_package_revision_update_detected(monkeypatch):
    run = _mock_version_and_policy(monkeypatch, "45.2", "ngspice:\n  Installed: 45.2+ds-1\n  Candidate: 45.2+ds-2\n", compare_code=0)
    status = installer.check_for_update(NGSPICE)
    assert status.update_available
    assert run.call_args_list[2].args[0] == ["dpkg", "--compare-versions", "45.2+ds-1", "lt", "45.2+ds-2"]


def test_apt_binary_from_other_source_is_not_upgraded(monkeypatch):
    run = _mock_version_and_policy(monkeypatch, "45.2", "ngspice:\n  Installed: 42.0+ds-1\n  Candidate: 46.0+ds-1\n")
    result = installer.check_for_update(NGSPICE)
    assert result.candidate_version is None
    assert not result.update_available
    assert run.call_count == 2


def test_dpkg_compare_failure_becomes_unknown(monkeypatch):
    _mock_version_and_policy(monkeypatch, "45.2", "ngspice:\n  Installed: 45.2+ds-1\n  Candidate: 45.2+ds-2\n", compare_code=2)
    result = installer.check_for_update(NGSPICE)
    assert result.candidate_version is None
    assert not result.update_available


def test_update_dry_run_and_platform_guard(monkeypatch, capsys):
    run = Mock()
    monkeypatch.setattr(installer.subprocess, "run", run)
    assert installer.update_tool(NGSPICE, APT_OS, dry_run=True)
    assert "sudo apt-get install --only-upgrade -y ngspice" in capsys.readouterr().out
    assert not installer.update_tool(NGSPICE, OTHER_OS)
    run.assert_not_called()


def test_update_runs_only_upgrade_and_checks_exit_status(monkeypatch):
    run = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(installer.subprocess, "run", run)
    assert installer.update_tool(NGSPICE, APT_OS)
    run.assert_called_once_with(["sudo", "apt-get", "install", "--only-upgrade", "-y", "ngspice"])
    run.return_value.returncode = 100
    assert not installer.update_tool(NGSPICE, APT_OS)


def test_update_missing_package_and_process_error(monkeypatch):
    no_package = ToolSpec("custom", ["custom", "--version"], r"(\d+)", None)
    assert not installer.update_tool(no_package, APT_OS)
    monkeypatch.setattr(installer.subprocess, "run", Mock(side_effect=OSError("missing sudo")))
    assert not installer.update_tool(NGSPICE, APT_OS)


def test_windows_choco_candidate_and_upgrade(monkeypatch):
    monkeypatch.setattr(installer, "detect_os", lambda: WINDOWS_OS)
    monkeypatch.setattr(installer.shutil, "which", lambda name: "C:/ngspice.exe")
    run = Mock(side_effect=[
        subprocess.CompletedProcess(NGSPICE.check_cmd, 0, "ngspice-42.0", ""),
        subprocess.CompletedProcess(["choco", "list"], 0, "ngspice|42.0.0\n", ""),
        subprocess.CompletedProcess(["choco", "search"], 0, "ngspice|47.0.0\n", ""),
        SimpleNamespace(returncode=0),
        subprocess.CompletedProcess(["choco", "list"], 0, "ngspice|47.0.0\n", ""),
    ])
    monkeypatch.setattr(installer.subprocess, "run", run)
    status = installer.check_for_update(NGSPICE)
    assert status.candidate_version == "47.0.0"
    assert status.update_available
    assert installer.update_tool(NGSPICE, WINDOWS_OS)
    assert run.call_args_list[3].args[0] == ["choco", "upgrade", "ngspice", "-y"]


def test_windows_choco_malformed_candidate_is_unknown(monkeypatch, caplog):
    monkeypatch.setattr(installer, "detect_os", lambda: WINDOWS_OS)
    monkeypatch.setattr(installer.shutil, "which", lambda name: "C:/ngspice.exe")
    monkeypatch.setattr(installer.subprocess, "run", Mock(side_effect=[
        subprocess.CompletedProcess(NGSPICE.check_cmd, 0, "ngspice-42", ""),
        subprocess.CompletedProcess(["choco", "list"], 0, "ngspice|42.0.0\n", ""),
        subprocess.CompletedProcess(["choco", "search"], 0, "not a package row", ""),
    ]))
    with caplog.at_level(logging.WARNING):
        result = installer.check_for_update(NGSPICE)
    assert result.candidate_version is None
    assert "Malformed Windows candidate" in caplog.text


def test_windows_choco_unmanaged_binary_is_not_upgraded(monkeypatch):
    monkeypatch.setattr(installer, "detect_os", lambda: WINDOWS_OS)
    monkeypatch.setattr(installer.shutil, "which", lambda name: "C:/ngspice.exe")
    run = Mock(side_effect=[
        subprocess.CompletedProcess(NGSPICE.check_cmd, 0, "ngspice-42", ""),
        subprocess.CompletedProcess(["choco", "list"], 0, "kicad|10.0\n", ""),
    ])
    monkeypatch.setattr(installer.subprocess, "run", run)
    assert installer.check_for_update(NGSPICE).candidate_version is None
    assert run.call_count == 2


def test_windows_choco_version_pin_is_verified(monkeypatch):
    run = Mock(side_effect=[
        SimpleNamespace(returncode=0),
        subprocess.CompletedProcess(["choco", "list"], 0, "ngspice|47.0.0\n", ""),
    ])
    monkeypatch.setattr(installer.subprocess, "run", run)
    assert installer.install_tool(NGSPICE, WINDOWS_OS, version="47.0.0")
    assert run.call_args_list[0].args[0] == ["choco", "install", "ngspice", "-y", "--version", "47.0.0"]


def test_windows_ghdl_uses_winget(monkeypatch, capsys):
    ghdl = next(spec for spec in TOOLS if spec.name == "ghdl")
    run = Mock()
    monkeypatch.setattr(installer.subprocess, "run", run)
    assert installer.install_tool(ghdl, WINDOWS_OS, dry_run=True)
    assert "winget install --id ghdl.ghdl.ucrt64.mcode" in capsys.readouterr().out
    run.assert_not_called()


def test_windows_winget_show_candidate(monkeypatch):
    ghdl = next(spec for spec in TOOLS if spec.name == "ghdl")
    monkeypatch.setattr(installer, "detect_os", lambda: WINDOWS_OS)
    monkeypatch.setattr(installer.shutil, "which", lambda name: "C:/ghdl.exe")
    monkeypatch.setattr(installer.subprocess, "run", Mock(side_effect=[
        subprocess.CompletedProcess(ghdl.check_cmd, 0, "GHDL 4.0.0", ""),
        subprocess.CompletedProcess(["winget", "show"], 0, "Found GHDL\nVersion: 6.0.0\n", ""),
    ]))
    assert installer.check_for_update(ghdl).update_available


def test_windows_winget_exact_version_is_verified(monkeypatch):
    ghdl = next(spec for spec in TOOLS if spec.name == "ghdl")
    monkeypatch.setattr(installer.shutil, "which", lambda name: "C:/ghdl.exe")
    run = Mock(side_effect=[
        SimpleNamespace(returncode=0),
        subprocess.CompletedProcess(ghdl.check_cmd, 0, "GHDL 6.0.0", ""),
    ])
    monkeypatch.setattr(installer.subprocess, "run", run)
    assert installer.install_tool(ghdl, WINDOWS_OS, version="6.0.0")
    assert run.call_args_list[0].args[0][:5] == ["winget", "install", "--id", "ghdl.ghdl.ucrt64.mcode", "--exact"]


def test_windows_winget_unrecognized_show_output_is_unknown(monkeypatch):
    ghdl = next(spec for spec in TOOLS if spec.name == "ghdl")
    monkeypatch.setattr(installer, "detect_os", lambda: WINDOWS_OS)
    monkeypatch.setattr(installer.shutil, "which", lambda name: "C:/ghdl.exe")
    monkeypatch.setattr(installer.subprocess, "run", Mock(side_effect=[
        subprocess.CompletedProcess(ghdl.check_cmd, 0, "GHDL 4.0.0", ""),
        subprocess.CompletedProcess(["winget", "show"], 0, "localized output", ""),
    ]))
    assert installer.check_for_update(ghdl).candidate_version is None
