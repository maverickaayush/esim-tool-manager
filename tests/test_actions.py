import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from esim_tool_manager import actions


def test_action_log_round_trip_and_limit(tmp_path):
    path = tmp_path / "actions.log"
    actions.record_action("install", "ngspice", "ok", "45.2", path)
    actions.record_action("update", "iverilog", "skipped", "already current", path)
    records = actions.recent_actions(1, path)
    assert len(records) == 1
    assert records[0]["action"] == "update"
    assert records[0]["at"].endswith("+00:00")
    assert path.stat().st_mode & 0o777 == 0o600


def test_missing_and_malformed_log_lines(tmp_path):
    path = tmp_path / "actions.log"
    assert actions.recent_actions(path=path) == []
    path.write_text("not json\n" + json.dumps({"at": "time", "action": "install", "tool": "ghdl", "outcome": "ok"}) + "\n")
    assert len(actions.recent_actions(path=path)) == 1


def test_log_limit_must_be_positive(tmp_path):
    with pytest.raises(ValueError):
        actions.recent_actions(0, tmp_path / "actions.log")
