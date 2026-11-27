"""Disks moving across synthetic frames: each must be sent exactly once."""
import pytest

from conftest import R, make_frame
from disk_sorter.classification import Classifier
from disk_sorter.detection import detect
from disk_sorter.sorter import Sorter

pytestmark = pytest.mark.skip(reason="old pipeline; rewritten in Task 6")

CLASSES = ["yellow", "purple", "blue"]
FPS = 30


class FakeOut:
    def __init__(self):
        self.sent = []

    def send(self, code, speed=None):
        self.sent.append((code, speed))
        return f"C{code}\n"


@pytest.fixture
def sorter(cfg):
    clf = Classifier(CLASSES, unknown_threshold=20)
    for c in CLASSES:
        (*_, lab), = detect(make_frame([(320, 240, c)]), cfg.detection)
        clf.teach([lab], c)
    return Sorter(cfg, clf, FakeOut())


def run_belt(sorter, disks, px_per_frame, frames):
    """disks = [(x, start_y, colour)] moving down the frame at a fixed speed."""
    events = []
    for i in range(frames):
        y_off = i * px_per_frame
        visible = [(x, y + y_off, c) for x, y, c in disks if -R < y + y_off < 480 + R]
        events += sorter.process(make_frame(visible, seed=i), i / FPS)
    return events


def test_each_disk_sent_once_with_varied_spacing(sorter):
    # Uneven gaps along the belt, some disks side by side.
    disks = [(200, -40, "yellow"), (440, -60, "blue"), (320, -200, "purple"),
             (200, -320, "blue"), (440, -330, "yellow"), (320, -560, "purple")]
    events = run_belt(sorter, disks, px_per_frame=12, frames=110)
    assert len(events) == len(disks)
    assert sorted(e.label for e in events) == sorted(c for *_, c in disks)
    assert len(sorter.out.sent) == len(disks)


def test_speed_is_measured_in_mm_per_s(sorter):
    (ev,) = run_belt(sorter, [(320, -40, "blue")], px_per_frame=10, frames=50)
    px_per_mm = 2 * R / sorter.cfg.tracking.disk_diameter_mm
    expected = 10 * FPS / px_per_mm                  # ~91 mm/s
    assert ev.speed_mm_s == pytest.approx(expected, rel=0.08)
    assert sorter.out.sent == [(3, ev.speed_mm_s)]


def test_disk_stopping_on_the_line_triggers_once(sorter):
    line = sorter.tracker.line_pixels((480, 640))
    events = []
    for i in range(60):
        y = min(line - 50 + i * 5, line + 10)        # moves over the line, then stops
        events += sorter.process(make_frame([(320, y, "yellow")], seed=i), i / FPS)
    assert [e.label for e in events] == ["yellow"]


def test_unknown_colour_is_sent_as_code_0(sorter):
    run_belt(sorter, [(320, -40, "green")], px_per_frame=12, frames=40)
    assert [code for code, _ in sorter.out.sent] == [0]


def test_upward_belt(sorter):
    sorter.tracker.__init__(type(sorter.cfg.tracking)(direction="up"))
    events = []
    for i in range(45):
        events += sorter.process(make_frame([(320, 520 - 12 * i, "purple")], seed=i), i / FPS)
    assert [e.label for e in events] == ["purple"]


def test_teach_on_crossing_teaches_instead_of_sending(sorter):
    sorter.teach_label = "blue"
    before = sorter.classifier.counts()["blue"]
    run_belt(sorter, [(320, -40, "blue")], px_per_frame=12, frames=40)
    assert sorter.classifier.counts()["blue"] == before + 1
    assert sorter.out.sent == []
