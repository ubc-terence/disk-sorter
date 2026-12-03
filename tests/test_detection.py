import cv2
import numpy as np
import pytest

from conftest import R, make_frame
from disk_sorter.config import Config, load_config
from disk_sorter.detection import ViewTooBusy, centre_lab, detect, detect_circles, to_lab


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


def test_both_channels_find_what_either_one_alone_misses(cfg):
    # Iso-luminant green: only "chroma" sees it. Washed-out white (yellow under glare on
    # the rig): only "gray" sees it. Blue: both see it, and it must come out once.
    frame = make_frame([(120, 240, (60, 140, 60)), (320, 240, (245, 245, 245)),
                        (520, 240, "blue")])
    cfg.detection.channel = "both"
    found = sorted(detect_circles(frame, cfg.detection))
    assert [(round(x, -1), round(y, -1)) for x, y, _ in found] == \
        [(120, 240), (320, 240), (520, 240)]


def test_both_is_a_valid_channel(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[detection]\nchannel = "both"\n')
    assert load_config(p).detection.channel == "both"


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


def thick_disk_frame(spots, r=60, size=(720, 1280)):
    """Disks seen slightly from the side, like on the rig: a soft shadow, the darker side
    wall, then the top face. Each layer adds its own circular edge."""
    img = np.full((*size, 3), (170, 190, 215), np.uint8)          # light wood-ish table
    for x, y, bgr in spots:
        cv2.circle(img, (x + 6, y + 16), r + 2, (120, 135, 150), -1, cv2.LINE_AA)  # shadow
        side = tuple(int(c * 0.6) for c in bgr)
        cv2.circle(img, (x + 3, y + 9), r, side, -1, cv2.LINE_AA)                  # side wall
        cv2.circle(img, (x, y), r, bgr, -1, cv2.LINE_AA)                            # top face
    img = cv2.GaussianBlur(img, (5, 5), 0).astype(np.float32)
    img += np.random.default_rng(1).normal(0, 3, img.shape)
    return np.clip(img, 0, 255).astype(np.uint8)


THICK = [(300, 330, (0, 215, 235)), (660, 90, (140, 40, 120)), (660, 570, (200, 100, 20))]


def test_auto_unlocked_reports_one_circle_per_thick_disk():
    """Before the belt locks there is no learned radius to space circles by; the side
    wall and shadow must not each come back as another disk."""
    c = Config()
    c.detection.radius = "auto"
    found = detect_circles(thick_disk_frame(THICK), c.detection)
    for x, y, _ in THICK:
        near = [f for f in found if np.hypot(f[0] - x, f[1] - y) < 60]
        assert len(near) == 1, f"disk at ({x}, {y}): {near}"
    assert len(found) == 3, found


def test_auto_unlocked_keeps_touching_disks_apart():
    c = Config()
    c.detection.radius = "auto"
    found = detect_circles(make_frame([(250, 240, "yellow"), (330, 240, "blue")]), c.detection)
    assert sorted(round(x, -1) for x, _, _ in found) == [250, 330]


def brick_wall(seed=0, size=(720, 1280)):
    """Background with no disks, at the scale seen behind the rig (bricks several times a
    disk's size): brick courses, a rail, noise. HoughCircles with a wide radius search
    finds dozens of circles in it. (A pattern of disk-sized rectangles is not covered:
    a circle inscribed in one has edges on most of its rim, like a real disk.)"""
    rng = np.random.default_rng(seed)
    img = np.full((*size, 3), (200, 205, 210), np.uint8)
    for y in range(0, size[0], 100):
        cv2.line(img, (0, y), (size[1] - 1, y), (150, 150, 155), 3)
        for x in range(0 if (y // 100) % 2 else 120, size[1], 240):
            cv2.line(img, (x, y), (x, y + 100), (150, 150, 155), 3)
    cv2.rectangle(img, (0, 100), (size[1] - 1, 130), (120, 120, 120), -1)
    img = cv2.GaussianBlur(img, (5, 5), 0).astype(np.float32) + rng.normal(0, 6, img.shape)
    return np.clip(img, 0, 255).astype(np.uint8)


def test_rim_check_removes_most_circles_on_a_brick_wall():
    """Straight lines and texture make HoughCircles invent circles; most have edges on
    only a few arcs of their rim. (Two lines a disk-width apart can still pass, as can
    genuinely round things: the check thins the background, it doesn't clear it.)"""
    c = Config()
    c.detection.radius = "auto"
    for seed in range(3):
        c.detection.min_rim = 0.0
        unchecked = len(detect_circles(brick_wall(seed), c.detection))
        c.detection.min_rim = 0.5
        checked = len(detect_circles(brick_wall(seed), c.detection))
        assert unchecked >= 10      # 28-31 before overlapping fits were merged (SAME_DISK)
        assert checked <= 0.4 * unchecked, (seed, checked, unchecked)   # measured ~0.3


def test_disks_in_front_of_a_wall_are_all_kept():
    c = Config()
    c.detection.radius = "auto"
    img = brick_wall()
    # colours with a clear brightness step from the pale wall (the gray channel can't see
    # a yellow as bright as the wall; that is what channel = "chroma" is for)
    spots = [(300, 400, (0, 140, 230)), (660, 560, (140, 40, 120)), (1000, 420, (200, 100, 20))]
    for x, y, bgr in spots:
        cv2.circle(img, (x, y), 60, bgr, -1, cv2.LINE_AA)
    found = detect_circles(img, c.detection)
    for x, y, _ in spots:
        assert sum(np.hypot(fx - x, fy - y) < 6 for fx, fy, _ in found) == 1, found


def test_disk_mostly_off_the_frame_is_not_reported():
    c = Config()
    c.detection.radius = "auto"
    img = np.full((480, 640, 3), 128, np.uint8)
    cv2.circle(img, (670, 240), 60, (200, 100, 20), -1, cv2.LINE_AA)   # 1/3 of rim in view
    assert detect_circles(img, c.detection) == []
    cv2.circle(img, (300, 240), 60, (200, 100, 20), -1, cv2.LINE_AA)   # fully in view
    (x, y, _), = detect_circles(img, c.detection)
    assert abs(x - 300) <= 3


def test_rim_check_can_be_switched_off():
    c = Config()
    c.detection.radius = "auto"
    c.detection.min_rim = 0.0
    assert len(detect_circles(brick_wall(), c.detection)) > 10


def test_region_ignores_everything_outside_and_keeps_frame_coordinates(cfg):
    frame = make_frame([(100, 240, "blue"), (320, 120, "yellow"), (540, 300, "purple")])
    cfg.detection.region = [200, 60, 440, 480]
    (x, y, r, lab), = detect(frame, cfg.detection)
    assert abs(x - 320) <= 3 and abs(y - 120) <= 3 and abs(r - R) <= 4
    assert lab[2] > 40                          # sampled on the yellow disk, not beside it


def test_region_past_the_frame_edge_is_clipped(cfg):
    cfg.detection.region = [200, 0, 5000, 5000]
    (x, *_), = detect(make_frame([(320, 240, "yellow")]), cfg.detection)
    assert abs(x - 320) <= 3


def test_region_outside_the_frame_is_an_error(cfg):
    cfg.detection.region = [2000, 0, 2500, 400]
    with pytest.raises(ValueError, match="outside the camera image"):
        detect(make_frame([]), cfg.detection)


@pytest.mark.parametrize("region", ["[1, 2, 3]", "[300, 0, 200, 400]", "[-5, 0, 200, 400]",
                                    "[0.5, 0, 200, 400]", '"belt"'])
def test_bad_region_is_refused_at_load(tmp_path, region):
    p = tmp_path / "c.toml"
    p.write_text(f"[detection]\nregion = {region}\n")
    with pytest.raises(ValueError, match="region"):
        load_config(p)


def test_region_loads(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[detection]\nregion = [315, 0, 985, 720]\n")
    assert load_config(p).detection.region == [315, 0, 985, 720]
    assert Config().detection.region == []


def texture(size=(480, 640), cell=6, seed=0):
    """A coarse random texture, like a knitted sleeve filling the view."""
    h, w = size
    g = np.random.default_rng(seed).integers(0, 255, (h // cell, w // cell), np.uint8)
    g = cv2.resize(g, (w, h), interpolation=cv2.INTER_NEAREST)
    return cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)


def test_textured_view_is_refused_before_the_slow_search(cfg, monkeypatch):
    monkeypatch.setattr(cv2, "HoughCircles", lambda *a, **k: pytest.fail("searched"))
    with pytest.raises(ViewTooBusy):
        detect(texture(), cfg.detection)


def test_crowded_belt_is_not_too_busy(cfg):
    disks = [(x, y, "yellow") for x in range(60, 640, 100) for y in range(60, 480, 100)]
    assert len(detect(make_frame(disks), cfg.detection)) == len(disks)


def test_one_circle_for_two_fits_on_one_blurred_disk():
    """A fast disk is smeared to ~1.5 diameters; the brightness and colour searches can fit
    a circle at each end, about one radius apart. Solid disks are at least a diameter
    apart, so these are one disk (on the rig the second fit was sorted as another disk)."""
    from disk_sorter.detection import drop_nested
    assert drop_nested([(300, 400, 34), (300, 370, 35)]) == [(300, 400, 34)]
    assert drop_nested([(300, 400, 34), (300, 352, 34)]) == [(300, 400, 34)]


def test_touching_disks_are_still_two():
    from disk_sorter.detection import drop_nested
    assert drop_nested([(300, 400, 34), (300, 332, 34)]) == [(300, 400, 34), (300, 332, 34)]
    assert drop_nested([(300, 400, 40), (300, 335, 32)]) == [(300, 400, 40), (300, 335, 32)]
