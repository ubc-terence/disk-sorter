"""Typing a gate's distance in the launcher: the sorter's gate command, the launcher's
own write while the sorter is stopped, and the helpers."""
from types import SimpleNamespace

import pytest

from disk_sorter import app
from disk_sorter.config import Config, load_config
from disk_sorter.gui import gate_line, parse_mm, set_gate_in_file, gate_set_message

CONFIG = "[tracking]\nclassify_mm = -30.0\n\n[gates]\npositions_mm = [40.0, 90.0]   # pivots\n"


@pytest.fixture
def setup(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text(CONFIG)
    cfg = Config()
    cfg.gates.positions_mm = [40.0, 90.0]
    return SimpleNamespace(cfg=cfg), {"config_path": str(p)}, p


def test_gate_command_moves_and_saves(setup):
    sorter, state, p = setup
    msg = app.gate_command("gate 1 55.5", sorter, state)
    assert sorter.cfg.gates.positions_mm == [55.5, 90.0]
    assert load_config(p).gates.positions_mm == [55.5, 90.0]
    assert "# pivots" in p.read_text()
    assert gate_set_message(msg)


@pytest.mark.parametrize("line", [
    "gate 2 30",        # not after gate 1
    "gate 1 -40",       # upstream of the classify line
    "gate 3 100",       # no gate 3
    "gate 1 abc", "gate 1", "gate 1 nan", "gate 1 inf",
])
def test_bad_gate_commands_change_nothing(setup, line):
    sorter, state, p = setup
    msg = app.gate_command(line, sorter, state)
    assert msg.startswith("set gate: ")
    assert sorter.cfg.gates.positions_mm == [40.0, 90.0]
    assert p.read_text() == CONFIG


def test_gate_lines_are_whole_line_commands():
    lines, keys = app.split_commands(["gate 1 50", "g", "1", "servo save"])
    assert lines == ["gate 1 50", "servo save"] and keys == "g1"


def test_launcher_writes_the_file_while_stopped(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text(CONFIG)
    msg = set_gate_in_file(str(p), 2, 75.0)
    assert load_config(p).gates.positions_mm == [40.0, 75.0] and gate_set_message(msg)
    msg = set_gate_in_file(str(p), 2, 20.0)
    assert msg.startswith("set gate: ") and load_config(p).gates.positions_mm == [40.0, 75.0]


def test_helpers():
    assert gate_line(2, 61.24) == "gate 2 61.2"
    assert gate_line(1, 40) == "gate 1 40.0"
    assert parse_mm(" 61.5 ") == 61.5 and parse_mm("-10") == -10.0
    assert parse_mm("abc") is None and parse_mm("nan") is None and parse_mm("") is None
    assert gate_set_message("gate 2 set to 61.5 mm (saved to config.toml)")
    assert not gate_set_message("set gate: belt not locked yet")


def test_gate_command_with_in_and_out_times(setup):
    sorter, state, p = setup
    msg = app.gate_command("gate 2 85 0.3 0.05", sorter, state)
    cfg = load_config(p)
    assert cfg.gates.positions_mm == [40.0, 85.0]
    assert cfg.gates.in_s == [0.23, 0.3] and cfg.gates.out_s == [0.0, 0.05]
    assert sorter.cfg.gates.in_s == [0.23, 0.3] and sorter.cfg.gates.out_s == [0.0, 0.05]
    assert gate_set_message(msg) and "in 0.3 s, out 0.05 s" in msg


@pytest.mark.parametrize("line", ["gate 1 40 -0.1 0", "gate 1 40 0.2 3", "gate 1 40 0.2",
                                  "gate 1 40 nan 0"])
def test_bad_times_change_nothing(setup, line):
    sorter, state, p = setup
    assert app.gate_command(line, sorter, state).startswith("set gate: ")
    assert p.read_text() == CONFIG and sorter.cfg.gates.in_s == [0.23, 0.23]


@pytest.mark.parametrize("toml", ["in_s = [0.2]", "out_s = [0.0, -1]", "in_s = [0.2, 2.5]",
                                  "out_s = [true, 0]"])
def test_bad_times_in_config_rejected(tmp_path, toml):
    p = tmp_path / "c.toml"
    p.write_text(f"[gates]\npositions_mm = [40.0, 90.0]\n{toml}\n")
    with pytest.raises(ValueError, match="_s must list"):
        load_config(p)


def test_launcher_writes_times_while_stopped(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text(CONFIG)
    msg = set_gate_in_file(str(p), 1, 45.0, 0.4, 0.1)
    cfg = load_config(p)
    assert cfg.gates.positions_mm == [45.0, 90.0] and cfg.gates.in_s == [0.4, 0.23]
    assert cfg.gates.out_s == [0.1, 0.0] and gate_set_message(msg)
    assert gate_line(1, 45.0, 0.4, 0.1) == "gate 1 45.0 0.4 0.1"
