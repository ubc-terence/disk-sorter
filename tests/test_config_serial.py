from pathlib import Path

import pytest

from disk_sorter.config import Config, load_config
from disk_sorter.serial_out import SerialOut, format_gates

ROOT = Path(__file__).resolve().parent.parent


def test_repo_config_matches_defaults():
    # config.toml documents every default; keep the two in step.
    # These are tuned to this rig's belt, view, gates and board (set-gate and Save angles
    # write some of them), so they alone may differ.
    cfg = load_config(ROOT / "config.toml")
    d, g = Config().detection, Config().gates
    cfg.detection.region, cfg.detection.param1, cfg.detection.param2 = [], d.param1, d.param2
    cfg.detection.channel = d.channel
    cfg.gates.positions_mm, cfg.gates.rest_deg = g.positions_mm, g.rest_deg
    cfg.gates.divert_deg, cfg.serial.port = g.divert_deg, ""
    cfg.gates.in_s, cfg.gates.out_s = g.in_s, g.out_s
    assert cfg == Config()


def test_missing_config_gives_defaults(tmp_path):
    assert load_config(tmp_path / "nope.toml") == Config()


def test_unknown_key_is_an_error(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[detection]\nmin_radius = 3\n")
    with pytest.raises(ValueError, match="min_radius"):
        load_config(p)


def test_partial_config_overrides_only_given_keys(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[serial]\nport = "/dev/cu.x"\n[detection]\nmin_r = 33\n')
    cfg = load_config(p)
    assert (cfg.serial.port, cfg.serial.baud, cfg.detection.min_r) == ("/dev/cu.x", 115200, 33)


def test_gate_format():
    assert format_gates(0) == "G0\n"
    assert format_gates(3) == "G3\n"


def test_set_gates_change_and_heartbeat():
    out = SerialOut("")
    assert out.set_gates(1, 0.0) == "G1\n"
    assert out.set_gates(1, 0.1) is None
    assert out.set_gates(1, 0.25) == "G1\n"
    assert out.set_gates(0, 0.26) == "G0\n"


def test_serial_degrades_without_port():
    out = SerialOut("")
    assert not out.connected
    assert out.set_gates(1, 0.0) == "G1\n"
    assert out.poll() == []


def test_serial_degrades_with_bad_port():
    out = SerialOut("/dev/does-not-exist")
    assert not out.connected
    out.set_gates(3, 0.0)
    out.close()


def test_direction_accepts_names_and_degrees(tmp_path):
    for v, ok in [('"auto"', True), ('"left"', True), ("30", True), ("-90.5", True),
                  ('"sideways"', False), ("400", False)]:
        p = tmp_path / "c.toml"; p.write_text(f"[tracking]\ndirection = {v}\n")
        if ok: load_config(p)
        else:
            with pytest.raises(ValueError, match="direction"): load_config(p)


def test_routes_validated(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[gates]\nroutes = { yellow = 3 }\n")
    with pytest.raises(ValueError, match="gate 3"): load_config(p)
    p.write_text("[gates]\nroutes = { green = 1 }\n")
    with pytest.raises(ValueError, match="green"): load_config(p)


def test_radius_mode_validated(tmp_path):
    p = tmp_path / "c.toml"; p.write_text('[detection]\nradius = "big"\n')
    with pytest.raises(ValueError, match="radius"): load_config(p)


def test_disk_diameter_default():
    assert Config().tracking.disk_diameter_mm == 24.65


@pytest.mark.parametrize("toml,match", [
    ("[gates]\nroutes = { yellow = true }\n", "must be a gate number"),
    ("[gates]\nroutes = { yellow = 1.0 }\n", "must be a gate number"),
    ("[gates]\npositions_mm = []\n", "at least one gate"),
    ("[gates]\npositions_mm = [90.0, 40.0]\nroutes = {}\n", "strictly ascending"),
    ("[gates]\npositions_mm = [40.0, 40.0]\nroutes = {}\n", "strictly ascending"),
    ("[tracking]\nclassify_mm = 50.0\n", "downstream of the classify line"),
    ("[tracking]\nlearn_min = 16\n", "learn_min"),
])
def test_gate_and_learning_settings_validated(tmp_path, toml, match):
    p = tmp_path / "c.toml"
    p.write_text(toml)
    with pytest.raises(ValueError, match=match):
        load_config(p)


def test_close_sends_all_closed_first():
    class Port:
        def __init__(self):
            self.written, self.closed = [], False

        def write(self, data):
            self.written.append(data)

        def close(self):
            self.closed = True

    out = SerialOut("")
    out.port = port = Port()
    out.set_gates(1, 0.0)
    out.close()
    assert port.written == [b"G1\n", b"G0\n"] and port.closed and not out.connected
    out.close()                                    # already closed: no-op


def test_close_survives_a_failing_write():
    class Port:
        closed = False

        def write(self, data):
            raise OSError("unplugged")

        def close(self):
            self.closed = True

    out = SerialOut("")
    out.port = port = Port()
    out.close()
    assert port.closed and not out.connected
