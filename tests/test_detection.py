import cv2
import numpy as np

from conftest import R, make_frame
from disk_sorter.detection import centre_lab, detect, detect_circles, to_lab


def test_finds_each_disk_at_its_position(cfg):
    spots = [(120, 240), (320, 120), (520, 360)]
    frame = make_frame([(x, y, c) for (x, y), c in zip(spots, ["yellow", "purple", "blue"])])
    found = sorted(detect_circles(frame, cfg.detection))
    assert len(found) == 3
    for (x, y, r), (ex, ey) in zip(found, sorted(spots)):
        assert abs(x - ex) <= 3 and abs(y - ey) <= 3
        assert abs(r - R) <= 4


def test_empty_frame_has_no_disks(cfg):
    assert detect_circles(make_frame([]), cfg.detection) == []


def test_radius_limits_reject_other_sizes(cfg):
    small = make_frame([(320, 240, "yellow")], r=15)
    assert detect_circles(small, cfg.detection) == []


def test_centre_sampling_ignores_the_rim():
    # Blue disk with a thick yellow rim: the centre sample must still read blue.
    img = np.full((200, 200, 3), 128, np.uint8)
    cv2.circle(img, (100, 100), 40, (0, 215, 235), -1)
    cv2.circle(img, (100, 100), 25, (200, 100, 20), -1)
    L, a, b = centre_lab(to_lab(img), 100, 100, 40, centre_frac=0.5)
    assert b < -20          # blue has strongly negative b*


def test_chroma_channel_finds_disk_as_bright_as_the_belt(cfg):
    # Green with the same luma as the grey belt: invisible to "gray", not to "chroma".
    frame = make_frame([(320, 240, (60, 140, 60))])
    assert detect_circles(frame, cfg.detection) == []
    cfg.detection.channel = "chroma"
    (x, y, r), = detect_circles(frame, cfg.detection)
    assert abs(x - 320) <= 3 and abs(y - 240) <= 3


def test_chroma_channel_finds_all_three_colours(cfg):
    cfg.detection.channel = "chroma"
    frame = make_frame([(120, 240, "yellow"), (320, 240, "purple"), (520, 240, "blue")])
    assert len(detect_circles(frame, cfg.detection)) == 3


def test_detect_returns_lab_per_disk(cfg):
    out = detect(make_frame([(320, 240, "yellow")]), cfg.detection)
    assert len(out) == 1
    x, y, r, lab = out[0]
    assert lab[2] > 40      # yellow has strongly positive b*


def test_auto_finds_any_size(cfg):
    cfg.detection.radius = "auto"
    for rad in (25, 40, 60):
        found = detect_circles(make_frame([(320, 240, "yellow")], r=rad), cfg.detection)
        assert len(found) == 1
        assert abs(found[0][2] - rad) <= 4


def test_auto_filters_to_learned_radius(cfg):
    cfg.detection.radius = "auto"
    frame = make_frame([(150, 240, "yellow")], r=25)
    cv2.circle(frame, (450, 240), 40, (200, 100, 20), -1, cv2.LINE_AA)
    assert len(detect_circles(frame, cfg.detection)) == 2
    (x, y, r), = detect_circles(frame, cfg.detection, learned_r=40)
    assert abs(x - 450) <= 3 and abs(r - 40) <= 4
