"""Launcher helpers: command line, port listing, settings, and the sorter subprocess."""
import queue
import sys
import time
from types import SimpleNamespace

import pytest

from disk_sorter import gui

PY = "/venv/bin/python"
BASE = [PY, "-u", "-m", "disk_sorter", "--stdin-commands", "--config", "config.toml",
        "--camera", "1"]


def test_build_command_board():
    assert gui.build_command(PY, 1, "/dev/cu.usbmodem1", False, False) == \
        BASE + ["--port", "/dev/cu.usbmodem1"]


def test_build_command_no_board():
    assert gui.build_command(PY, 1, "/dev/cu.usbmodem1", True, False) == BASE + ["--no-serial"]


def test_build_command_no_port_uses_config():
    assert gui.build_command(PY, 1, "", False, False) == BASE


def test_build_command_calibrate_and_config():
    cmd = gui.build_command(PY, 1, "", True, True, config="rig.toml")
    assert cmd == [PY, "-u", "-m", "disk_sorter", "--stdin-commands", "--config", "rig.toml",
                   "--camera", "1", "--no-serial", "--calibrate"]


def port(device, vid):
    return SimpleNamespace(device=device, vid=vid)


def test_list_ports_usb_only_espressif_first(monkeypatch):
    found = [port("COM9", 0x1234), port("COM1", None), port("COM5", 0x303A)]
    monkeypatch.setattr("serial.tools.list_ports.comports", lambda: found)
    assert gui.list_ports() == ["COM5", "COM9"]


def test_list_ports_without_pyserial(monkeypatch):
    monkeypatch.setitem(sys.modules, "serial.tools", None)
    monkeypatch.setitem(sys.modules, "serial.tools.list_ports", None)
    assert gui.list_ports() == []


def test_open_files_per_platform(monkeypatch):
    calls = []
    monkeypatch.setattr(gui.subprocess, "run", lambda cmd, **k: calls.append(cmd))
    monkeypatch.setattr(gui.os, "startfile", lambda f: calls.append(("startfile", f)),
                        raising=False)
    gui.open_files(["a.jpg", "b.jpg"], platform="darwin")
    gui.open_files(["a.jpg", "b.jpg"], platform="win32")
    gui.open_files(["a.jpg"], platform="linux")
    assert calls == [["open", "a.jpg", "b.jpg"], ("startfile", "a.jpg"),
                     ("startfile", "b.jpg"), ["xdg-open", "a.jpg"]]


def test_settings_roundtrip(tmp_path):
    p = tmp_path / ".launcher.json"
    d = {"camera": 2, "port": "/dev/cu.x", "no_board": True, "calibrate": True}
    gui.save_settings(p, d)
    assert gui.load_settings(p, default_camera=0) == d


def test_settings_missing_or_corrupt_gives_defaults(tmp_path):
    p = tmp_path / ".launcher.json"
    defaults = {"camera": 3, "port": "", "no_board": False, "calibrate": False}
    assert gui.load_settings(p, default_camera=3) == defaults
    p.write_text("{not json")
    assert gui.load_settings(p, default_camera=3) == defaults
    p.write_text('{"camera": "two", "port": 5}')
    assert gui.load_settings(p, default_camera=3) == defaults


def drain_until(q, want, timeout=3.0):
    end = time.monotonic() + timeout
    got = []
    while time.monotonic() < end:
        try:
            got.append(q.get(timeout=0.1))
        except queue.Empty:
            continue
        if want in got[-1]:
            return got
    pytest.fail(f"{want!r} not seen in {got}")


ECHO = ("import sys\n"
        "print('ready', flush=True)\n"
        "for l in sys.stdin:\n"
        "    print('got', l.strip(), flush=True)\n"
        "    if l.strip() == 'q': break\n")


def test_sorter_process_echo(tmp_path):
    proc = gui.SorterProcess()
    proc.start([sys.executable, "-u", "-c", ECHO], cwd=tmp_path)
    assert proc.running
    drain_until(proc.lines, "ready")
    proc.send("p")
    drain_until(proc.lines, "got p")
    proc.stop()
    assert not proc.running


def test_sorter_process_stderr_is_captured(tmp_path):
    proc = gui.SorterProcess()
    proc.start([sys.executable, "-u", "-c", "import sys; sys.stderr.write('oops\\n')"],
               cwd=tmp_path)
    drain_until(proc.lines, "oops")
    proc.stop()


def test_sorter_process_stop_kills_stubborn(tmp_path):
    proc = gui.SorterProcess()
    proc.start([sys.executable, "-c",
                "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "time.sleep(60)"], cwd=tmp_path)
    t = time.monotonic()
    proc.stop(timeout=0.5)
    assert not proc.running
    assert time.monotonic() - t < 5


def test_sorter_process_exits_on_its_own(tmp_path):
    proc = gui.SorterProcess()
    proc.start([sys.executable, "-c", "print('bye')"], cwd=tmp_path)
    drain_until(proc.lines, "bye")
    end = time.monotonic() + 3
    while proc.running and time.monotonic() < end:
        time.sleep(0.05)
    assert not proc.running
    proc.send("p")         # no-op, no exception
    proc.stop()            # no-op, no exception


def test_pick_port_replaces_missing_saved_port():
    assert gui.pick_port("/dev/cu.usbmodem9", ["/dev/cu.usbmodem1"]) == "/dev/cu.usbmodem1"
    assert gui.pick_port("", ["/dev/cu.usbmodem1", "/dev/cu.usbmodem2"]) == "/dev/cu.usbmodem1"
    assert gui.pick_port("/dev/cu.usbmodem2",
                         ["/dev/cu.usbmodem1", "/dev/cu.usbmodem2"]) == "/dev/cu.usbmodem2"
    assert gui.pick_port("/dev/cu.usbmodem9", []) == "/dev/cu.usbmodem9"


@pytest.mark.parametrize("line", [
    "stall at 16:03:10: frame took 5.65 s, mostly detect (...)",
    "warning: gate 2 at 90 mm is outside the view (max 74 mm)",
    "warning: camera: could not set autofocus off to 0 (driver reports -1)",
    "conflict at gate 2",
    "board: ERR bad command",
    "board: watchdog: gates closed",
    "could not start the sorter: [Errno 2] No such file",
    "camera returned no frame; stopping",
    "Traceback (most recent call last):",
    "set gate: need exactly one disk in view (found 0)",
])
def test_problem_lines_are_highlighted(line):
    assert gui.line_tag(line) == "problem"


@pytest.mark.parametrize("line", [
    "disk #12: yellow d=1.3 -> gate 1", "taught 3 sample(s) as blue",
    "gate 1 set to 41.5 mm (saved to config.toml)", "serial: connected to COM5 @ 115200",
    "SET GATE: press 1-2", "set gate: cancelled",
])
def test_ordinary_lines_are_not(line):
    assert gui.line_tag(line) is None


def test_log_keeps_only_the_newest_lines():
    assert gui.lines_to_drop(2500, 2000) == 500
    assert gui.lines_to_drop(1999, 2000) == 0
