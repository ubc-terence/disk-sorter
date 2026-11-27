import pytest

from disk_sorter.calibration import BeltCalibration, BeltFrame
from disk_sorter.config import DetectionConfig, TrackingConfig


def make(**tkw):
    return BeltCalibration(TrackingConfig(**tkw), DetectionConfig())


def feed(cal, n, r, angle_deg):
    import math

    a = math.radians(angle_deg)
    for _ in range(n):
        cal.add(r, (50 * math.cos(a), 50 * math.sin(a)))


def test_locks_after_three():
    cal = make()
    cal.add(39, (0, 50))
    cal.add(40, (0, 50))
    assert cal.locked is False
    assert cal.progress == (2, 3)
    cal.add(41, (0, 50))
    assert cal.locked is True
    assert cal.radius_px == 40
    assert cal.angle_deg == pytest.approx(90)


@pytest.mark.parametrize("angle", [30, 225])
def test_any_angle(angle):
    cal = make()
    feed(cal, 3, 40, angle)
    assert cal.angle_deg == pytest.approx(angle, abs=1)


def test_one_backwards_drag_does_not_flip():
    cal = make()
    feed(cal, 5, 40, 90)
    cal.add(40, (0, -50))
    assert cal.angle_deg == pytest.approx(90, abs=5)


def test_window_rolls_to_new_mount():
    cal = make()
    feed(cal, 15, 40, 90)
    feed(cal, 9, 60, 0)
    assert cal.radius_px == 60
    assert cal.angle_deg == pytest.approx(0, abs=15)


def test_pinned_values():
    cal = BeltCalibration(
        TrackingConfig(direction=30), DetectionConfig(radius="manual", min_r=30, max_r=50)
    )
    assert cal.locked is True
    assert cal.radius_px == 40
    assert cal.angle_deg == pytest.approx(30)


def test_named_direction_pinned():
    assert make(direction="left").angle_deg == pytest.approx(180)


def test_zero_displacement_ignored():
    cal = make()
    cal.add(40, (0, 0))
    assert cal.progress == (0, 3)


def test_frame_requires_lock_and_scales():
    cal = make()
    assert cal.frame((480, 640, 3)) is None
    feed(cal, 3, 40, 90)
    f = cal.frame((480, 640, 3))
    assert f.centre == (320, 240)
    assert f.px_per_mm == pytest.approx(2 * 40 / 24.65)


def test_frame_mm():
    f = BeltFrame((320, 240), (0, 1), 2.0)
    assert f.s_mm(320, 300) == 30.0
    assert f.s_mm(500, 240) == 0.0
    assert f.point(30) == (320, 300)


def test_reset():
    cal = make()
    feed(cal, 3, 40, 90)
    cal.reset()
    assert cal.locked is False
    assert cal.progress == (0, 3)
