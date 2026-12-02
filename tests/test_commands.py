"""Key / stdin commands handled by app.handle_command, the stdin reader, and CLI flags."""
import io

import pytest

from disk_sorter import app
from disk_sorter import __main__ as cli
from disk_sorter.classification import Classifier
from disk_sorter.config import Config
from disk_sorter.sorter import Sorter

CLASSES = ["yellow", "purple", "blue"]


class FakeOut:
    connected = False

    def set_gates(self, mask, t):
        return f"G{mask}\n"

    def poll(self):
        return []


@pytest.fixture
def setup():
    clf = Classifier(CLASSES, unknown_threshold=20)
    sorter = Sorter(Config(), clf, FakeOut())
    saves = []
    state = {"calibrate": False}
    return sorter, clf, state, lambda: saves.append(1), saves


def cmd(setup, ch):
    sorter, _, state, save, _ = setup
    return app.handle_command(ch, sorter, state, save)


def test_quit(setup):
    assert cmd(setup, "q") is True


def test_teach_cycle(setup):
    sorter = setup[0]
    seen = []
    for _ in range(4):
        assert cmd(setup, "t") is False
        seen.append(sorter.teach_label)
    assert seen == ["yellow", "purple", "blue", None]


def test_overlay_toggle(setup):
    cmd(setup, "k")
    assert setup[2]["calibrate"] is True
    cmd(setup, "k")
    assert setup[2]["calibrate"] is False


def test_reset_learning_called(setup, monkeypatch):
    sorter = setup[0]
    calls = []
    monkeypatch.setattr(sorter, "reset_learning", lambda: calls.append(1))
    cmd(setup, "r")
    assert calls == [1]


def test_teach_now_uses_in_band_detections(setup):
    sorter, clf = setup[0], setup[1]
    sorter.detections = [(100, 100, 40, (50.0, 10.0, 10.0))]
    cmd(setup, "2")
    assert clf.counts()["purple"] == 1
    assert setup[4]


def test_unknown_and_out_of_range_ignored(setup):
    sorter, clf = setup[0], setup[1]
    sorter.detections = [(100, 100, 40, (50.0, 10.0, 10.0))]
    before = clf.counts()
    for ch in ("x", "4", ""):
        assert cmd(setup, ch) is False
    assert clf.counts() == before


def test_clear_saves(setup):
    sorter, clf, _, _, saves = setup
    clf.teach([(50.0, 10.0, 10.0)], "yellow")
    cmd(setup, "c")
    assert all(v == 0 for v in clf.counts().values())
    assert saves


def test_stdin_reader():
    q = app.start_stdin_reader(io.StringIO("1\n\ng1\n"))
    assert q.get(timeout=1) == "1"
    assert q.get(timeout=1) == "g1"
    with pytest.raises(Exception):
        q.get(timeout=0.2)


def test_port_and_stdin_flags(monkeypatch, tmp_path):
    seen = {}

    def fake_run(cfg, **kw):
        seen["cfg"], seen["kw"] = cfg, kw

    monkeypatch.setattr(cli, "run", fake_run)
    cfg_path = tmp_path / "c.toml"
    cfg_path.write_text("")
    cli.main(["--config", str(cfg_path), "--port", "/dev/cu.x", "--stdin-commands"])
    assert seen["cfg"].serial.port == "/dev/cu.x"
    assert seen["kw"]["stdin_commands"] is True
    assert seen["kw"]["config_path"] == str(cfg_path)


def test_no_flags_keep_defaults(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(cli, "run", lambda cfg, **kw: seen.update(cfg=cfg, kw=kw))
    cfg_path = tmp_path / "c.toml"
    cfg_path.write_text('[serial]\nport = "/dev/cu.cfg"\n')
    cli.main(["--config", str(cfg_path)])
    assert seen["cfg"].serial.port == "/dev/cu.cfg"
    assert seen["kw"]["stdin_commands"] is False


def test_sorter_survives_launcher_dying():
    """stdin and stdout both close (launcher killed): later prints must not kill it."""
    import subprocess
    import sys
    child = ("import sys, time\n"
             "from disk_sorter import app\n"
             "app.start_stdin_reader(on_eof=app.detach_output)\n"
             "time.sleep(1.0)\n"
             "for _ in range(200): print('disk sorted ' * 20)\n"
             "sys.stderr.write('still here\\n')\n")
    proc = subprocess.Popen([sys.executable, "-u", "-c", child], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    proc.stdin.close()
    proc.stdout.close()
    proc.stderr.close()
    assert proc.wait(timeout=10) == 0
