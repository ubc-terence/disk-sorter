"""Servo start/end angles: config, serial messages, the sorter's servo command and the
launcher helpers."""
from types import SimpleNamespace

import pytest

from disk_sorter import app
from disk_sorter.config import Config, load_config, write_servo_angles
from disk_sorter.gui import parse_angle, servo_line
from disk_sorter.serial_out import SerialOut, format_angles

READY = b"disk sorter gate controller ready\n"


class Port:
    def __init__(self, incoming=b""):
        self.written, self.incoming = [], incoming

    @property
    def in_waiting(self):
        return len(self.incoming)

    def read(self, n):
        data, self.incoming = self.incoming[:n], self.incoming[n:]
        return data

    def write(self, data):
        self.written.append(data)

    def close(self):
        pass


def fake_out(rest=(0, 0), divert=(60, 60)):
    out = SerialOut("", rest_deg=list(rest), divert_deg=list(divert))
    out.port = Port()
    return out


# --- config ------------------------------------------------------------------------
def test_angle_defaults_match_firmware():
    g = Config().gates
    assert g.rest_deg == [0, 0] and g.divert_deg == [60, 60]


@pytest.mark.parametrize("toml", [
    "rest_deg = [0]",                 # one per gate
    "divert_deg = [60, 181]",         # 0..180
    "rest_deg = [-1, 0]",
    "rest_deg = [0.5, 0]",            # whole degrees
    "divert_deg = [true, 60]",
])
def test_bad_angles_rejected(tmp_path, toml):
    p = tmp_path / "c.toml"
    p.write_text(f"[gates]\npositions_mm = [40.0, 90.0]\n{toml}\n")
    with pytest.raises(ValueError, match="_deg"):
        load_config(p)


def test_write_servo_angles_keeps_the_rest(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[gates]\npositions_mm = [40.0, 90.0]   # pivots\n"
                 "rest_deg = [0, 0]       # closed\nmargin_mm = 4.0\n\n[serial]\nport = \"x\"\n")
    write_servo_angles(p, [10, 5], [70, 65])
    cfg = load_config(p)
    assert cfg.gates.rest_deg == [10, 5] and cfg.gates.divert_deg == [70, 65]
    assert cfg.gates.margin_mm == 4.0 and cfg.serial.port == "x"
    assert "rest_deg = [10, 5]       # closed" in p.read_text()


# --- serial ------------------------------------------------------------------------
def test_format_angles():
    assert format_angles(1, 10, 70) == "A1 10 70\n"


def test_angles_sent_on_connect():
    out = fake_out((10, 5), (70, 65))
    out.send_angles()
    assert out.port.written == [b"A1 10 70\n", b"A2 5 65\n"]


def test_set_angles_and_pose():
    out = fake_out()
    out.set_angles(2, 15, 75)
    out.pose(2, divert=True)
    out.pose(1, divert=False)
    assert out.port.written == [b"A2 15 75\n", b"M2D\n", b"M1R\n"]
    assert out.rest_deg == [0, 15] and out.divert_deg == [60, 75]


def test_angles_resent_after_board_reset():
    out = fake_out((10, 5), (70, 65))
    out.port.incoming = b"ACK G1\n" + READY
    lines = out.poll()
    assert lines == ["ACK G1", "disk sorter gate controller ready"]
    assert out.port.written == [b"A1 10 70\n", b"A2 5 65\n"]


def test_angle_calls_without_board_are_harmless():
    out = SerialOut("")
    out.set_angles(1, 10, 70)
    out.pose(1, divert=True)
    out.send_angles()


# --- the sorter's servo command --------------------------------------------------
def servo_setup(tmp_path):
    cfg = Config()
    out = fake_out()
    sorter = SimpleNamespace(cfg=cfg, out=out)
    p = tmp_path / "c.toml"
    p.write_text("[gates]\npositions_mm = [40.0, 90.0]\n")
    return sorter, out, {"config_path": str(p)}, p


def test_servo_move_sets_angles_and_pose(tmp_path):
    sorter, out, state, _ = servo_setup(tmp_path)
    msg = app.servo_command("servo 1 12 72 divert", sorter, state)
    assert out.port.written == [b"A1 12 72\n", b"M1D\n"]
    assert sorter.cfg.gates.rest_deg == [12, 0] and sorter.cfg.gates.divert_deg == [72, 60]
    assert "gate 1" in msg


def test_servo_save_writes_config(tmp_path):
    sorter, out, state, p = servo_setup(tmp_path)
    app.servo_command("servo 2 5 65 rest", sorter, state)
    msg = app.servo_command("servo save", sorter, state)
    cfg = load_config(p)
    assert cfg.gates.rest_deg == [0, 5] and cfg.gates.divert_deg == [60, 65]
    assert "saved" in msg


@pytest.mark.parametrize("line", ["servo 3 0 60 rest", "servo 1 0 200 rest",
                                  "servo 1 0 60 sideways", "servo 1 x 60 rest", "servo"])
def test_bad_servo_commands_change_nothing(tmp_path, line):
    sorter, out, state, _ = servo_setup(tmp_path)
    msg = app.servo_command(line, sorter, state)
    assert out.port.written == [] and msg.startswith("servo: ")
    assert sorter.cfg.gates.rest_deg == [0, 0]


def test_servo_lines_are_not_split_into_keys():
    # "servo 1 10 70 rest" as single keys would teach (1), reset learning (r), ...
    lines, keys = app.split_commands(["servo 1 10 70 rest", "g1", "k"])
    assert lines == ["servo 1 10 70 rest"] and keys == "g1k"


# --- launcher helpers -------------------------------------------------------------
def test_servo_line():
    assert servo_line(2, 10, 70, divert=True) == "servo 2 10 70 divert"
    assert servo_line(1, 0, 60, divert=False) == "servo 1 0 60 rest"


@pytest.mark.parametrize("text,value", [("10", 10), (" 180 ", 180), ("0", 0),
                                        ("181", None), ("-1", None), ("ab", None),
                                        ("", None), ("12.5", None)])
def test_parse_angle(text, value):
    assert parse_angle(text) == value


def test_servo_set_without_pose(tmp_path):
    sorter, out, state, _ = servo_setup(tmp_path)
    app.servo_command("servo 1 12 72", sorter, state)
    assert out.port.written == [b"A1 12 72\n"]
    assert sorter.cfg.gates.rest_deg == [12, 0]


def test_save_lines_send_the_boxes_first():
    from disk_sorter.gui import save_lines
    assert save_lines([("10", "70"), ("5", " 65 ")]) == [
        "servo 1 10 70", "servo 2 5 65", "servo save"]


@pytest.mark.parametrize("boxes", [[("10", "70"), ("abc", "65")], [("10", "181"), ("5", "65")]])
def test_save_lines_refuse_a_bad_box(boxes):
    from disk_sorter.gui import save_lines
    assert save_lines(boxes) is None


def test_typed_but_not_entered_value_is_saved(tmp_path):
    # A box changed without Return: Save must store what the box shows.
    from disk_sorter.gui import save_lines
    sorter, out, state, p = servo_setup(tmp_path)
    for line in save_lines([("0", "72"), ("0", "60")]):
        app.servo_command(line, sorter, state)
    assert load_config(p).gates.divert_deg == [72, 60]
