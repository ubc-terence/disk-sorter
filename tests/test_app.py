from collections import Counter
from types import SimpleNamespace

import numpy as np
import pytest

from conftest import belt_frames
from disk_sorter import app
from disk_sorter.classification import Classifier
from disk_sorter.config import Config
from disk_sorter.sorter import Sorter


def fake(locked, mask=0, settled=None):
    cal = SimpleNamespace(locked=locked, radius_px=40.0, angle_deg=90.0, progress=(1, 3))
    belt = SimpleNamespace(px_per_mm=3.24) if locked else None
    return SimpleNamespace(calibration=cal, belt=belt, mask=mask,
                           settled=locked if settled is None else settled)


def test_unlocked_text():
    assert "LEARNING 1/3" in app.belt_text(fake(False))


def test_locked_text():
    t = app.belt_text(fake(True))
    assert "locked r=" in t and "px/mm" in t and "dir" in t


def test_relearning_text():
    t = app.belt_text(fake(True, settled=False))
    assert t.startswith("RELEARNING") and "not sorting" in t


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


def _track(label=None, radius=40, lab=(0.0, 0.0, 0.0)):
    from disk_sorter.tracking import Track
    tr = Track(7, label=label)
    tr.radii.append(radius)
    tr.labs.append(np.array(lab))
    return tr


def test_classified_disk_shows_its_fixed_label():
    s = _sorter()
    s.classifier.teach([np.array([50.0, 0.0, 60.0])], "yellow")
    purple_lab = (30.0, 40.0, -30.0)
    assert app.label_text(s, _track(label="purple", lab=(50.0, 0.0, 60.0))) == \
        ("purple", "purple")
    label, text = app.label_text(s, _track(lab=purple_lab))     # live: nearest sample
    assert label == "unknown" and text.startswith("unknown ")


def test_speed_text_along_the_belt():
    from disk_sorter.calibration import BeltFrame
    tr = _track()
    for i in range(16):
        tr.points.append((i / 30, 100.0, 50.0 + 4 * i))         # 120 px/s down
    belt = BeltFrame((320.0, 240.0), (0.0, 1.0), 4.0)
    assert app.speed_text(tr, belt) == "#7 v=30 mm/s"
    assert app.speed_text(_track(), belt) == "#7 v=-- mm/s"


def test_status_lines_show_view_warnings():
    s = _sorter()
    s.view_warnings = ["warning: gate 2 at 90 mm is outside the view (max 57 mm)"]
    assert s.view_warnings[0] in app.status_lines(s, 30.0, False, Counter())


def test_text_shadow_lines_up_with_the_text():
    """The dark outline must hug the light text along the whole string. (In OpenCV 5 a
    thicker stroke also widens each glyph, so a thick shadow drifts right of the text.)"""
    img = np.full((60, 600, 3), 128, np.uint8)
    app._text(img, "#12 v=34 mm/s  yellow 4.2 s=-12 mm  LEARNING 2/3", (10, 40))
    light = np.nonzero(img[..., 0] > 200)
    dark = np.nonzero(img[..., 0] < 50)
    assert light[1].size and dark[1].size
    # the shadow may stick out by its own 1-2 px outline, not run on past the text
    assert int(dark[1].max()) - int(light[1].max()) <= 2


def run_app(monkeypatch, slow_step=None, frames=4):
    """app.run on a fake camera; frame 3 (and the first camera read) sleeps past STALL_S."""
    import time

    import cv2

    count = {"read": 0}

    class Cap:
        def read(self):
            count["read"] += 1
            if count["read"] == 1 or (slow_step == "camera" and count["read"] == 3):
                time.sleep(app.STALL_S + 0.1)
            return count["read"] <= frames, np.full((120, 160, 3), 128, np.uint8)

        def release(self):
            pass

    def slow(step, fn):
        def w(*a):
            if slow_step == step and count["read"] == 3:
                time.sleep(app.STALL_S + 0.1)
            return fn(*a)
        return w

    cfg = Config()
    cfg.classification.samples_file = "does-not-exist.json"
    monkeypatch.setattr(app, "open_camera", lambda c: Cap())
    monkeypatch.setattr(Sorter, "process", slow("detect", Sorter.process))
    monkeypatch.setattr(cv2, "imshow", slow("display", lambda *a: None))
    monkeypatch.setattr(cv2, "waitKey", slow("window", lambda ms: -1))
    monkeypatch.setattr(cv2, "destroyAllWindows", lambda: None)
    app.run(cfg, use_serial=False)


@pytest.mark.parametrize("step", ["camera", "detect", "display", "window"])
def test_stall_is_logged_with_its_step(monkeypatch, capsys, step):
    run_app(monkeypatch, step)
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("stall")]
    assert len(lines) == 1
    assert f"mostly {step}" in lines[0]


def test_no_stall_line_when_frames_are_quick(monkeypatch, capsys):
    run_app(monkeypatch)          # only the camera's slow first frame, which is normal
    assert "stall" not in capsys.readouterr().out


def test_busy_view_is_shown_and_clears(monkeypatch):
    from test_detection import texture

    s = _sorter()
    s.process(texture(), 0.0)
    assert s.detections == [] and s.view_busy
    assert any("VIEW BLOCKED" in ln for ln in app.status_lines(s, 30, False, Counter()))
    from conftest import make_frame
    s.process(make_frame([(320, 240, "yellow")]), 0.1)
    assert len(s.detections) == 1 and not s.view_busy
    assert not any("VIEW BLOCKED" in ln for ln in app.status_lines(s, 30, False, Counter()))
