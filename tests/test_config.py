import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from esim_tool_manager import config


@pytest.fixture
def isolated_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SHELL", "/bin/bash")
    return tmp_path


def test_config_round_trip_and_private_permissions(isolated_home):
    tool_path = isolated_home / "my tools" / "ngspice"
    config.set_tool_preference("ngspice", str(tool_path), "45.2+ds-1")
    loaded = config.load_config()
    assert loaded.tools["ngspice"].install_path == str(tool_path)
    assert loaded.tools["ngspice"].preferred_version == "45.2+ds-1"
    assert json.loads(config.config_path().read_text())["tools"]["ngspice"]["preferred_version"] == "45.2+ds-1"
    assert config.config_path().stat().st_mode & 0o777 == 0o600


def test_set_preference_preserves_existing_values(isolated_home):
    config.set_tool_preference("iverilog", "/usr/bin/iverilog", "12.0-3")
    config.set_tool_preference("iverilog", preferred_version="12.0-4")
    loaded = config.load_config()
    assert loaded.tools["iverilog"].install_path == "/usr/bin/iverilog"
    assert loaded.tools["iverilog"].preferred_version == "12.0-4"


def test_last_checked_is_utc_timestamp(isolated_home):
    config.mark_checked()
    assert config.load_config().last_checked.endswith("+00:00")


def test_env_export_uses_quoted_path_and_deduplicates_directory(isolated_home):
    executable = isolated_home / "my tools" / "ngspice"
    config.set_tool_preference("ngspice", str(executable))
    config.set_tool_preference("ghdl", str(executable.parent / "ghdl"))
    rendered = config.render_env(config.load_config())
    assert "export NGSPICE_PATH=" in rendered
    assert "export GHDL_PATH=" in rendered
    assert "'my tools'" not in rendered  # the whole path is shell-quoted
    assert rendered.count("export PATH=") == 1
    assert "'$PATH'" not in rendered


def test_default_export_never_touches_shell_rc(isolated_home):
    rc = isolated_home / ".bashrc"
    rc.write_text("# original\n")
    config.set_tool_preference("ngspice", "/usr/bin/ngspice")
    output = config.write_env_file(config.load_config())
    assert output.exists()
    assert "NGSPICE_PATH" in output.read_text()
    assert rc.read_text() == "# original\n"


def test_explicit_apply_is_idempotent_and_preserves_rc_mode(isolated_home):
    rc = isolated_home / ".bashrc"
    rc.write_text("# original\n")
    os.chmod(rc, 0o644)
    config.set_tool_preference("ngspice", "/usr/bin/ngspice")
    config.apply_shell_rc(config.load_config())
    once = rc.read_text()
    config.apply_shell_rc(config.load_config())
    assert rc.read_text() == once
    assert once.count("# >>> esim-tool-manager >>>") == 1
    assert "# original" in once
    assert rc.stat().st_mode & 0o777 == 0o644


def test_incomplete_managed_block_refuses_to_edit(isolated_home):
    rc = isolated_home / ".bashrc"
    rc.write_text("# >>> esim-tool-manager >>>\nuser content\n")
    with pytest.raises(ValueError):
        config.apply_shell_rc(config.ManagerConfig())
    assert "user content" in rc.read_text()


def test_apply_preserves_user_content_after_managed_block(isolated_home):
    rc = isolated_home / ".bashrc"
    rc.write_text("before\n# >>> esim-tool-manager >>>\nold\n# <<< esim-tool-manager <<<\n\n\nafter\n")
    config.apply_shell_rc(config.ManagerConfig())
    assert rc.read_text().endswith("\n\nafter\n")


def test_corrupt_config_is_preserved_before_replacement(isolated_home):
    path = config.config_path()
    path.parent.mkdir(parents=True)
    path.write_text("{broken json")
    config.mark_checked()
    assert path.with_name("config.json.invalid").read_text() == "{broken json"
    assert config.load_config().last_checked is not None


def test_wrong_schema_config_is_preserved_before_replacement(isolated_home):
    path = config.config_path()
    path.parent.mkdir(parents=True)
    path.write_text('{"tools": []}')
    config.mark_checked()
    assert path.with_name("config.json.invalid").read_text() == '{"tools": []}'


def test_duplicate_managed_blocks_refuse_to_edit(isolated_home):
    rc = isolated_home / ".bashrc"
    block = "# >>> esim-tool-manager >>>\nold\n# <<< esim-tool-manager <<<\n"
    rc.write_text(block + block)
    with pytest.raises(ValueError):
        config.apply_shell_rc(config.ManagerConfig())
    assert rc.read_text() == block + block


def test_unsupported_shell_is_rejected(isolated_home):
    with pytest.raises(ValueError):
        config.shell_rc_path("/usr/bin/fish")


def test_invalid_version_or_path_is_rejected(isolated_home):
    with pytest.raises(ValueError):
        config.set_tool_preference("ngspice", preferred_version="42;rm")
    with pytest.raises(ValueError):
        config.set_tool_preference("ngspice", install_path="bad\npath")
    assert not config.config_path().exists()
