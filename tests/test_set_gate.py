"""Setting a gate position from a disk held at its pivot, and saving it to the config."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from disk_sorter import app
from disk_sorter.config import Config, load_config, write_gate_positions

CONFIG = """# top comment
[tracking]
classify_mm = -30.0    # classify line

[gates]
# Gate pivots: mm from the image centre
positions_mm = [40.0, 90.0]    # gate 1 first
margin_mm = 4.0        # mm

[serial]
port = ""
"""


class FakeBelt:
    """s_mm is simply x / 10 so tests choose positions directly."""

    def s_mm(self, x, y):
        return x / 10


def fake_sorter(disks_x=(), locked=True, in_band=lambda r: True, settled=True):
    cfg = Config()
    cfg.gates.positions_mm = [40.0, 90.0]
    return SimpleNamespace(
        cfg=cfg,
        calibration=SimpleNamespace(locked=locked),
        settled=settled,
        belt=FakeBelt() if locked else None,
        detections=[(x, 0, 40, (50.0, 0.0, 0.0)) for x in disks_x],
        in_band_radius=in_band)


@pytest.fixture
def cfg_file(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(CONFIG)
    return p


def test_sets_gate_and_writes_file(cfg_file):
    sorter = fake_sorter([923])            # s = 92.3 mm -> 92.5
    msg = app.set_gate(sorter, 2, str(cfg_file))
    assert sorter.cfg.gates.positions_mm == [40.0, 92.5]
    assert "gate 2 set to 92.5 mm" in msg
    new = cfg_file.read_text().splitlines()
    old = CONFIG.splitlines()
    assert len(new) == len(old)
    changed = [(a, b) for a, b in zip(old, new) if a != b]
    assert changed == [("positions_mm = [40.0, 90.0]    # gate 1 first",
                        "positions_mm = [40.0, 92.5]    # gate 1 first")]
    assert load_config(cfg_file).gates.positions_mm == [40.0, 92.5]


def test_refuses_when_not_locked(cfg_file):
    sorter = fake_sorter([500], locked=False)
    assert "not locked" in app.set_gate(sorter, 1, str(cfg_file))
    assert cfg_file.read_text() == CONFIG
    assert sorter.cfg.gates.positions_mm == [40.0, 90.0]


@pytest.mark.parametrize("xs", [(), (500, 700)])
def test_refuses_zero_or_two_disks(cfg_file, xs):
    msg = app.set_gate(fake_sorter(xs), 1, str(cfg_file))
    assert "exactly one disk" in msg and f"found {len(xs)}" in msg
    assert cfg_file.read_text() == CONFIG


def test_out_of_band_disks_do_not_count(cfg_file):
    sorter = fake_sorter([500, 700], in_band=lambda r: False)
    assert "found 0" in app.set_gate(sorter, 1, str(cfg_file))


def test_refuses_out_of_order(cfg_file):
    sorter = fake_sorter([300])            # 30 mm, upstream of gate 1 at 40
    msg = app.set_gate(sorter, 2, str(cfg_file))
    assert "ascending" in msg
    assert sorter.cfg.gates.positions_mm == [40.0, 90.0]
    assert cfg_file.read_text() == CONFIG


def test_refuses_upstream_of_classify_line(cfg_file):
    sorter = fake_sorter([-400])           # -40 mm, upstream of classify_mm -30
    assert "classify" in app.set_gate(sorter, 1, str(cfg_file))
    assert sorter.cfg.gates.positions_mm == [40.0, 90.0]


def test_write_gate_positions_missing_line(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[gates]\nmargin_mm = 4.0\n\n[serial]\nport = \"\"\n")
    write_gate_positions(p, [20.0, 50.5])
    cfg = load_config(p)
    assert cfg.gates.positions_mm == [20.0, 50.5] and cfg.gates.margin_mm == 4.0


def test_write_gate_positions_missing_section(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[serial]\nport = \"\"\n")
    write_gate_positions(p, [20.0, 50.0])
    assert load_config(p).gates.positions_mm == [20.0, 50.0]


def test_write_gate_positions_missing_file(tmp_path):
    p = tmp_path / "c.toml"
    write_gate_positions(p, [20.0, 50.0])
    assert load_config(p).gates.positions_mm == [20.0, 50.0]


def test_g_then_digit_via_handle_command(monkeypatch):
    calls = []
    monkeypatch.setattr(app, "set_gate", lambda s, g, path: calls.append(g) or "ok")
    sorter = fake_sorter([500])
    sorter.classifier = SimpleNamespace(teach=lambda *a: pytest.fail("taught"))
    state = {"calibrate": False, "config_path": "x.toml"}
    app.handle_command("g", sorter, state, lambda: None)
    assert state["pending_gate"]
    app.handle_command("2", sorter, state, lambda: None)
    assert calls == [2] and not state["pending_gate"]
    app.handle_command("g", sorter, state, lambda: None)
    app.handle_command("x", sorter, state, lambda: None)
    assert not state["pending_gate"]
    app.handle_command("g", sorter, state, lambda: None)
    app.handle_command("1", sorter, state, lambda: None)
    assert calls == [2, 1]


def test_g_then_gate_out_of_range_cancels(monkeypatch):
    calls = []
    monkeypatch.setattr(app, "set_gate", lambda s, g, path: calls.append(g) or "ok")
    sorter = fake_sorter([500])
    sorter.classifier = SimpleNamespace(teach=lambda *a: pytest.fail("taught"))
    state = {"calibrate": False, "config_path": "x.toml"}
    app.handle_command("g", sorter, state, lambda: None)
    app.handle_command("3", sorter, state, lambda: None)
    assert calls == [] and not state["pending_gate"]


def test_status_shows_pending_gate():
    sorter = SimpleNamespace(cfg=Config())
    assert app.pending_gate_text(sorter, {"pending_gate": True}) == "SET GATE: press 1-2"
    assert app.pending_gate_text(sorter, {}) is None


def test_load_config_messages_unchanged(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[gates]\npositions_mm = [90.0, 40.0]\n")
    with pytest.raises(ValueError, match="strictly ascending"):
        load_config(p)
    p.write_text("[gates]\npositions_mm = [-40.0, 40.0]\n")
    with pytest.raises(ValueError, match="downstream of the classify line"):
        load_config(p)


def test_refuses_when_not_settled(cfg_file):
    sorter = fake_sorter([500], settled=False)
    assert "not settled" in app.set_gate(sorter, 1, str(cfg_file))
    assert cfg_file.read_text() == CONFIG
    assert sorter.cfg.gates.positions_mm == [40.0, 90.0]


@pytest.mark.parametrize("gates", [
    "[gates]\npositions_mm = [\n  40.0,\n  90.0,\n]\n",
    "gates = { positions_mm = [40.0, 90.0] }\n",
    '["gates"]\npositions_mm = [40.0, 90.0]\n',
])
def test_refuses_when_rewrite_would_break_config(tmp_path, gates):
    p = tmp_path / "c.toml"
    p.write_text(gates)
    sorter = fake_sorter([500])
    msg = app.set_gate(sorter, 1, str(p))
    assert "edit it by hand" in msg
    assert p.read_text() == gates
    assert sorter.cfg.gates.positions_mm == [40.0, 90.0]
    load_config(p)


def test_set_gate_on_a_real_locked_sorter(tmp_path):
    """End to end: a real Sorter learns the belt from moving disks, then a disk held
    still sets gate 1 at its true position along the belt."""
    import math

    from conftest import belt_frames, make_frame
    from disk_sorter.classification import Classifier
    from disk_sorter.sorter import Sorter

    class Out:
        def set_gates(self, mask, t):
            return ""

    r, angle, speed = 40, 90, 6.0                 # belt runs down the 640x480 frame
    cfg = Config()
    cfg.gates.positions_mm = [10.0, 35.0]
    sorter = Sorter(cfg, Classifier(["yellow", "purple", "blue"]), Out())
    disks = [(-r - k * 140.0, 0.0, "yellow") for k in range(4)]
    t = 0.0
    for frame, t in belt_frames(disks, angle, r, speed, 260):
        sorter.process(frame, t)
        if sorter.calibration.locked and sorter.settled and sorter.belt is not None:
            break
    assert sorter.calibration.locked and sorter.settled
    still = make_frame([(320, 300, "yellow")], r=r)
    for k in range(1, 4):
        sorter.process(still, t + k / 30)
    (x, y, *_), = sorter.detections
    expected = round(sorter.belt.s_mm(x, y) * 2) / 2          # what set_gate must save
    drawn = sorter.belt.s_mm(320, 300)                          # where the disk really is
    p = tmp_path / "config.toml"
    p.write_text(Path("config.toml").read_text())
    msg = app.set_gate(sorter, 1, str(p))
    assert msg.startswith("gate 1 set to"), msg
    assert sorter.cfg.gates.positions_mm[0] == expected
    assert math.isclose(expected, drawn, abs_tol=1.0)
    assert load_config(p).gates.positions_mm == [expected, 35.0]


def test_write_gate_positions_is_utf8_whatever_the_system_encoding(tmp_path):
    """Windows' default encoding is cp1252; run in a child that uses plain ASCII."""
    import os
    import subprocess
    import sys
    p = tmp_path / "c.toml"
    p.write_bytes("# 40 \u00b0 caf\u00e9 \u2014\n[gates]\npositions_mm = [40.0, 90.0]\n".encode())
    env = {**os.environ, "LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"}
    subprocess.run([sys.executable, "-c", "import sys; from disk_sorter.config import "
                    "write_gate_positions as w; w(sys.argv[1], [41.0, 90.0])", str(p)],
                   env=env, check=True)
    assert p.read_bytes().decode() == \
        "# 40 \u00b0 caf\u00e9 \u2014\n[gates]\npositions_mm = [41.0, 90.0]\n"
