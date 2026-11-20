import pytest

from conftest import make_frame
from disk_sorter.classification import UNKNOWN, Classifier
from disk_sorter.detection import detect

CLASSES = ["yellow", "purple", "blue"]


def lab_of(cfg, colour, **kw):
    (_, _, _, lab), = detect(make_frame([(320, 240, colour)], **kw), cfg.detection)
    return lab


@pytest.fixture
def taught(cfg):
    clf = Classifier(CLASSES, unknown_threshold=20)
    for c in CLASSES:
        clf.teach([lab_of(cfg, c, seed=1)], c)
    return clf


def test_teaching_records_samples(cfg):
    clf = Classifier(CLASSES)
    assert clf.teach([lab_of(cfg, "yellow")], "yellow") == 1
    assert clf.counts() == {"yellow": 1, "purple": 0, "blue": 0}
    with pytest.raises(ValueError):
        clf.teach([lab_of(cfg, "green")], "green")


def test_untaught_classifier_says_unknown(cfg):
    assert Classifier(CLASSES).classify(lab_of(cfg, "yellow"))[0] == UNKNOWN


def test_mixed_disks_classified_under_lighting_changes(cfg, taught):
    layout = [(110, 120, "blue"), (320, 120, "yellow"), (530, 120, "purple"),
              (110, 360, "purple"), (320, 360, "blue"), (530, 360, "yellow")]
    for gain in (0.85, 1.0, 1.15):      # +-15% exposure drift
        frame = make_frame(layout, gain=gain, seed=7)
        found = detect(frame, cfg.detection)
        assert len(found) == len(layout)
        for x, y, r, lab in found:
            expected = min(layout, key=lambda d: (d[0] - x) ** 2 + (d[1] - y) ** 2)[2]
            assert taught.classify(lab)[0] == expected, f"gain {gain} at {(x, y)}"


def test_far_colour_is_unknown(cfg, taught):
    label, d = taught.classify(lab_of(cfg, "green"))
    assert label == UNKNOWN and d > taught.unknown_threshold


def test_threshold_controls_unknown(cfg, taught):
    off_yellow = lab_of(cfg, (0, 170, 235))      # orange-ish yellow
    label, d = taught.nearest(off_yellow)
    assert label == "yellow"
    taught.unknown_threshold = d + 1
    assert taught.classify(off_yellow)[0] == "yellow"
    taught.unknown_threshold = d - 1
    assert taught.classify(off_yellow)[0] == UNKNOWN


def test_class_codes(taught):
    assert [taught.class_code(c) for c in CLASSES + [UNKNOWN]] == [1, 2, 3, 0]


def test_undo_clear_and_save_load(cfg, taught, tmp_path):
    taught.teach([lab_of(cfg, "blue", seed=2), lab_of(cfg, "blue", seed=3)], "blue")
    assert taught.undo() == 2
    assert sum(taught.counts().values()) == 3
    path = tmp_path / "samples.json"
    taught.save(path)
    other = Classifier(CLASSES)
    assert other.load(path) == 3
    assert other.classify(lab_of(cfg, "purple"))[0] == "purple"
    other.clear()
    assert other.counts() == {c: 0 for c in CLASSES}


def test_separation_report(taught):
    spread, gaps = taught.separation()
    assert set(spread) == set(CLASSES)
    assert min(gaps.values()) > taught.unknown_threshold
