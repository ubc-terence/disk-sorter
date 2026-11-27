from collections import Counter
from types import SimpleNamespace

import numpy as np

from conftest import belt_frames
from disk_sorter import app
from disk_sorter.classification import Classifier
from disk_sorter.config import Config
from disk_sorter.sorter import Sorter


def fake(locked, mask=0):
    cal = SimpleNamespace(locked=locked, radius_px=40.0, angle_deg=90.0, progress=(1, 3))
    belt = SimpleNamespace(px_per_mm=3.24) if locked else None
    return SimpleNamespace(calibration=cal, belt=belt, mask=mask)


def test_unlocked_text():
    assert "LEARNING 1/3" in app.belt_text(fake(False))


def test_locked_text():
    t = app.belt_text(fake(True))
    assert "locked r=" in t and "px/mm" in t and "dir" in t


def test_gate_text():
    assert app.gate_text(3) == "gates: 1 2"
    assert app.gate_text(0) == "gates: closed"
    assert app.gate_text(2) == "gates: 2"


def test_suggest_text():
    assert app.suggest_text(fake(True)) == "suggest min_r=32 max_r=48"


def _sorter():
    cfg = Config()
    cfg.detection.min_r, cfg.detection.max_r, cfg.detection.min_dist = 30, 50, 60
    clf = Classifier(cfg.classification.classes, unknown_threshold=20)
    return Sorter(cfg, clf)


def test_draw_unlocked_and_locked_do_not_raise():
    s = _sorter()
    frames = belt_frames([(-40, 0, "yellow"), (-300, 0, "yellow"), (-600, 0, "yellow")],
                         90, 40, 4, 220)
    drawn = set()
    for frame, t in frames:
        s.process(frame, t)
        locked = s.calibration.locked
        if (locked, bool(s.detections)) not in drawn and s.detections:
            drawn.add((locked, True))
            img = frame.copy()
            status = app.status_lines(s, 30.0, False, Counter()) + app.calibration_status(s)
            app.draw(img, s, True, status)
            assert img.shape == frame.shape
    assert drawn == {(False, True), (True, True)}
