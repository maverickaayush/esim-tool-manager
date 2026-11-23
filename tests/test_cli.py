import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from esim_tool_manager import cli
from esim_tool_manager.installer import CheckResult, UpdateStatus
from esim_tool_manager.dependencies import DependencyCheck
from esim_tool_manager import config
from esim_tool_manager.system import OSInfo


APT_OS = OSInfo(system="Linux", distro_id="ubuntu", distro_version="24.04")


@pytest.fixture(autouse=True)
def isolated_home(monkeypatch, tmp_path):
    """CLI tests must never write config or logs into the runner's HOME."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(cli, "check_tool", lambda spec: CheckResult(spec.name, False, None, None))


def test_update_parser_accepts_tool_and_all():
    parser = cli.build_parser()
    one = parser.parse_args(["update", "ngspice", "--dry-run"])
    assert (one.command, one.tool, one.all, one.dry_run) == ("update", "ngspice", False, True)
    all_tools = parser.parse_args(["update", "--all"])
    assert (all_tools.command, all_tools.tool, all_tools.all) == ("update", None, True)


@pytest.mark.parametrize("args", [
    ["update"], ["update", "ngspice", "--all"], ["update", "--all", "ngspice"],
])
def test_update_parser_rejects_invalid_combinations(args):
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(args)


def test_install_parser_uses_same_target_shape():
    parser = cli.build_parser()
    assert parser.parse_args(["install", "ngspice"]).tool == "ngspice"
    assert parser.parse_args(["install", "--all"]).all
    assert parser.parse_args(["install", "ngspice", "--version", "42.0"]).version == "42.0"


def test_update_available_invokes_backend_and_prints_transition(monkeypatch, capsys):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "check_for_update", lambda spec: UpdateStatus(spec.name, "42", "45.2+ds-1", True))
    upgrade = Mock(return_value=True)
    monkeypatch.setattr(cli, "update_tool", upgrade)
    assert cli.main(["update", "ngspice", "--dry-run"]) == 0
    assert "ngspice: 42 -> 45.2+ds-1 available" in capsys.readouterr().out
    assert upgrade.call_args.kwargs == {"os_info": APT_OS, "dry_run": True}


def test_update_all_skips_current_tools(monkeypatch, capsys):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "check_for_update", lambda spec: UpdateStatus(spec.name, "42", "42", False))
    upgrade = Mock()
    monkeypatch.setattr(cli, "update_tool", upgrade)
    assert cli.main(["update", "--all"]) == 0
    assert capsys.readouterr().out.count("already up to date") == len(cli.TOOLS)
    upgrade.assert_not_called()


def test_update_unknown_candidate_is_reported_and_skipped(monkeypatch, capsys):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "check_for_update", lambda spec: UpdateStatus(spec.name, "42", None, False))
    upgrade = Mock()
    monkeypatch.setattr(cli, "update_tool", upgrade)
    assert cli.main(["update", "ngspice"]) == 1
    assert "candidate version unknown" in capsys.readouterr().out
    upgrade.assert_not_called()


def test_update_unknown_tool_exits_two(monkeypatch, capsys):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    assert cli.main(["update", "not-a-tool"]) == 2
    assert "Unknown tool" in capsys.readouterr().out


def test_update_failure_returns_one(monkeypatch):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "check_for_update", lambda spec: UpdateStatus(spec.name, "42", "45", True))
    monkeypatch.setattr(cli, "update_tool", Mock(return_value=False))
    assert cli.main(["update", "ngspice"]) == 1


def test_doctor_and_text_report_include_known_issue(monkeypatch, capsys):
    from esim_tool_manager.known_issues import KnownIssue

    issue = KnownIssue("sample", "Sample issue", lambda os_info: True, "Description", "Remediation")
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "applicable_issues", lambda os_info: [issue])
    monkeypatch.setattr(cli, "check_all", lambda: [CheckResult("ngspice", True, "42", "/bin/ngspice")])
    monkeypatch.setattr(cli, "check_dependencies", lambda spec, **kwargs: DependencyCheck(spec.name, True, "42", status="ok"))
    assert cli.main(["doctor"]) == 0
    assert "[sample] Sample issue" in capsys.readouterr().out
    assert cli.main(["report"]) == 0
    text = capsys.readouterr().out
    assert "ngspice: OK (version: 42)" in text
    assert "Sample issue" in text


def test_check_install_doctor_and_report_flows(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "check_all", lambda: [CheckResult("ngspice", False, None, None)])
    monkeypatch.setattr(cli, "applicable_issues", lambda os_info: [])
    monkeypatch.setattr(cli, "check_dependencies", lambda spec, **kwargs: DependencyCheck(spec.name, False, None, status="missing"))
    install = Mock(return_value=True)
    monkeypatch.setattr(cli, "install_tool", install)

    assert cli.main(["check"]) == 1
    assert "[MISSING] ngspice" in capsys.readouterr().out

    assert cli.main(["install", "ngspice", "--dry-run"]) == 0
    install.assert_called_once()
    assert install.call_args.kwargs == {"os_info": APT_OS, "dry_run": True}
    capsys.readouterr()

    assert cli.main(["doctor"]) == 0
    assert "No known compatibility issues" in capsys.readouterr().out

    output = tmp_path / "report.json"
    assert cli.main(["report", "--json", "-o", str(output)]) == 0
    data = json.loads(output.read_text())
    assert data["tools"][0] == {"name": "ngspice", "installed": False, "version": None}
    assert data["dependencies"][0]["status"] == "missing"


def test_doctor_minimum_passes_requirement_to_checker(monkeypatch, capsys):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "applicable_issues", lambda os_info: [])
    checker = Mock(return_value=DependencyCheck("ngspice", True, "40", incompatible_version=True,
                                                status="incompatible", detail="Version 40 is below required 42"))
    monkeypatch.setattr(cli, "check_dependencies", checker)
    assert cli.main(["doctor", "--minimum", "ngspice=42"]) == 0
    assert checker.call_args_list[0].kwargs["minimum_version"] == "42"
    assert "incompatible" in capsys.readouterr().out


def test_invalid_minimum_and_all_with_version_are_rejected():
    with pytest.raises(SystemExit):
        cli.main(["doctor", "--minimum", "unknown=42"])
    with pytest.raises(SystemExit):
        cli.main(["doctor", "--minimum", "ngspice=bad"])
    with pytest.raises(SystemExit):
        cli.main(["install", "--all", "--version", "42"])
    with pytest.raises(SystemExit):
        cli.main(["doctor", "--dry-run"])


def test_doctor_fix_dry_run_delegates_missing_tool(monkeypatch):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "applicable_issues", lambda os_info: [])
    monkeypatch.setattr(cli, "check_dependencies", lambda spec, **kwargs: DependencyCheck(spec.name, False, None, status="missing"))
    install = Mock(return_value=True)
    monkeypatch.setattr(cli, "install_tool", install)
    assert cli.main(["doctor", "--fix", "--dry-run"]) == 0
    assert install.call_count == len(cli.TOOLS)
    assert install.call_args.kwargs == {"os_info": APT_OS, "dry_run": True}


def test_doctor_fix_can_target_one_tool(monkeypatch):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "applicable_issues", lambda os_info: [])
    monkeypatch.setattr(cli, "check_dependencies", lambda spec, **kwargs: DependencyCheck(spec.name, False, None, status="missing"))
    install = Mock(return_value=True)
    monkeypatch.setattr(cli, "install_tool", install)
    assert cli.main(["doctor", "--tool", "ngspice", "--fix", "--dry-run"]) == 0
    assert install.call_count == 1
    assert install.call_args.args[0].name == "ngspice"


def test_runtime_library_warning_renders_in_doctor_and_report(monkeypatch, capsys):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "applicable_issues", lambda os_info: [])
    monkeypatch.setattr(cli, "check_all", lambda: [CheckResult("ngspice", True, "45.2", "/usr/bin/ngspice")])
    monkeypatch.setattr(cli, "check_dependencies", lambda spec, **kwargs: DependencyCheck(
        spec.name, True, "45.2", status="missing", missing_libraries=["libmissing.so"]))

    assert cli.main(["doctor", "--tool", "ngspice"]) == 0
    assert "missing libraries: libmissing.so" in capsys.readouterr().out
    assert cli.main(["report", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["dependencies"][0]["missing_libraries"] == ["libmissing.so"]


def test_doctor_fix_rechecks_real_repair_result(monkeypatch, capsys):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "applicable_issues", lambda os_info: [])
    checker = Mock(side_effect=[
        DependencyCheck("ngspice", False, None, status="missing"),
        DependencyCheck("ngspice", True, "45.2", status="ok"),
    ])
    monkeypatch.setattr(cli, "check_dependencies", checker)
    install = Mock(return_value=True)
    monkeypatch.setattr(cli, "install_tool", install)
    assert cli.main(["doctor", "--tool", "ngspice", "--fix"]) == 0
    assert checker.call_count == 2
    assert "After repair: ok" in capsys.readouterr().out


def test_doctor_fix_does_not_claim_unmapped_runtime_repair(monkeypatch, capsys):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "applicable_issues", lambda os_info: [])
    monkeypatch.setattr(cli, "check_dependencies", lambda spec, **kwargs: DependencyCheck(
        spec.name, True, "45.2", status="missing", detail="Required dynamic libraries could not be resolved",
        missing_libraries=["libmissing.so"]))
    install = Mock()
    monkeypatch.setattr(cli, "install_tool", install)
    assert cli.main(["doctor", "--tool", "ngspice", "--fix"]) == 1
    assert "No automatic repair is available" in capsys.readouterr().out
    install.assert_not_called()


def test_install_exact_version_passes_pin_to_installer(monkeypatch):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    install = Mock(return_value=True)
    monkeypatch.setattr(cli, "install_tool", install)
    assert cli.main(["install", "ngspice", "--version", "42.0+ds-1"]) == 0
    assert install.call_args.kwargs == {"os_info": APT_OS, "dry_run": False, "version": "42.0+ds-1"}


def test_successful_install_remembers_detected_path(monkeypatch):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "install_tool", Mock(return_value=True))
    monkeypatch.setattr(cli, "check_tool", lambda spec: CheckResult(spec.name, True, "45.2", "/usr/bin/ngspice"))
    assert cli.main(["install", "ngspice"]) == 0
    assert config.load_config().tools["ngspice"].install_path == "/usr/bin/ngspice"


def test_successful_update_remembers_detected_path(monkeypatch):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "check_for_update", lambda spec: UpdateStatus(spec.name, "42", "45", True))
    monkeypatch.setattr(cli, "update_tool", Mock(return_value=True))
    monkeypatch.setattr(cli, "check_tool", lambda spec: CheckResult(spec.name, True, "45", "/usr/bin/ngspice"))

    assert cli.main(["update", "ngspice"]) == 0
    assert config.load_config().tools["ngspice"].install_path == "/usr/bin/ngspice"


def test_install_dry_run_does_not_save_path(monkeypatch):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "install_tool", Mock(return_value=True))
    monkeypatch.setattr(cli, "check_tool", Mock())
    assert cli.main(["install", "ngspice", "--dry-run"]) == 0
    assert config.load_config().tools == {}
    cli.check_tool.assert_not_called()


def test_config_detect_export_apply_and_log(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.setattr(cli, "check_tool", lambda spec: CheckResult(spec.name, True, "45.2", "/usr/bin/ngspice"))
    rc = tmp_path / ".bashrc"
    rc.write_text("# original\n")

    assert cli.main(["config", "set", "ngspice", "--detect", "--version", "45.2+ds-1"]) == 0
    assert config.load_config().tools["ngspice"].preferred_version == "45.2+ds-1"
    assert cli.main(["config", "export"]) == 0
    assert rc.read_text() == "# original\n"
    assert cli.main(["config", "export", "--apply"]) == 0
    assert "NGSPICE_PATH" in rc.read_text()
    capsys.readouterr()

    assert cli.main(["log", "--json"]) == 0
    entries = json.loads(capsys.readouterr().out)
    assert {entry["action"] for entry in entries} >= {"config-set", "config-export", "config-apply"}


def test_preferred_version_flows_into_install(monkeypatch):
    config.set_tool_preference("ngspice", preferred_version="45.2+ds-1")
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    install = Mock(return_value=True)
    monkeypatch.setattr(cli, "install_tool", install)
    assert cli.main(["install", "ngspice", "--dry-run"]) == 0
    assert install.call_args.kwargs["version"] == "45.2+ds-1"


def test_update_respects_pin_unless_overridden(monkeypatch, capsys):
    config.set_tool_preference("ngspice", preferred_version="45.2+ds-1")
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    candidate = Mock(return_value=UpdateStatus("ngspice", "45.2", "46.0", True))
    upgrade = Mock(return_value=True)
    monkeypatch.setattr(cli, "check_for_update", candidate)
    monkeypatch.setattr(cli, "update_tool", upgrade)

    assert cli.main(["update", "ngspice"]) == 0
    assert "pinned" in capsys.readouterr().out
    assert config.load_config().last_checked is not None
    candidate.assert_not_called()
    upgrade.assert_not_called()

    assert cli.main(["update", "ngspice", "--ignore-pin", "--dry-run"]) == 0
    candidate.assert_called_once()
    upgrade.assert_called_once()


def test_config_set_requires_a_value_and_missing_detection_fails(monkeypatch):
    assert cli.main(["config", "set", "ngspice"]) == 2
    monkeypatch.setattr(cli, "check_tool", lambda spec: CheckResult(spec.name, False, None, None))
    assert cli.main(["config", "set", "ngspice", "--detect"]) == 1
    assert config.load_config().tools == {}


def test_check_updates_last_checked(monkeypatch):
    monkeypatch.setattr(cli, "check_all", lambda: [CheckResult("ngspice", True, "45.2", "/usr/bin/ngspice")])
    assert cli.main(["check"]) == 0
    assert config.load_config().last_checked is not None


def test_check_and_report_can_include_update_status(monkeypatch, capsys):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "applicable_issues", lambda os_info: [])
    monkeypatch.setattr(cli, "check_all", lambda: [CheckResult("ngspice", True, "45.2", "/usr/bin/ngspice")])
    monkeypatch.setattr(cli, "check_dependencies", lambda spec, **kwargs: DependencyCheck(spec.name, True, "45.2", status="ok"))
    monkeypatch.setattr(cli, "check_for_update", lambda spec: UpdateStatus(spec.name, "45.2", "46.0", True))
    assert cli.main(["check", "--updates"]) == 0
    assert "update=yes candidate=46.0" in capsys.readouterr().out
    assert cli.main(["report", "--json", "--updates"]) == 0
    assert json.loads(capsys.readouterr().out)["updates"][0]["update_available"] is True


def test_check_survives_unwritable_config(monkeypatch):
    monkeypatch.setattr(cli, "check_all", lambda: [CheckResult("ngspice", True, "45.2", "/usr/bin/ngspice")])
    monkeypatch.setattr(cli, "mark_checked", Mock(side_effect=OSError("read-only home")))
    assert cli.main(["check"]) == 0


def test_config_apply_preflight_does_not_write_env_for_unsupported_shell(monkeypatch, tmp_path):
    config.set_tool_preference("ngspice", "/usr/bin/ngspice")
    monkeypatch.setenv("SHELL", "/usr/bin/fish")
    assert cli.main(["config", "export", "--apply"]) == 1
    assert not (tmp_path / ".config" / "esim-tool-manager" / "esim-tool-manager.env").exists()
    assert json.loads((tmp_path / ".config" / "esim-tool-manager" / "actions.log").read_text().splitlines()[-1])["action"] == "config-apply"


def test_report_write_error_returns_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "detect_os", lambda: APT_OS)
    monkeypatch.setattr(cli, "check_all", lambda: [])
    monkeypatch.setattr(cli, "applicable_issues", lambda os_info: [])
    assert cli.main(["report", "-o", str(tmp_path / "missing-parent" / "report.txt")]) == 1
