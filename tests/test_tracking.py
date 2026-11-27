import numpy as np
import pytest

from disk_sorter.config import TrackingConfig
from disk_sorter.tracking import CentroidTracker

FPS = 30
R = 20
JUMP = 1.5 * 2 * R
LAB = np.zeros(3)


def det(x, y):
    return (x, y, R, LAB)


def run(tracker, frames, t0=0.0):
    """frames: list of detection lists. Returns the tracks seen in the last frame."""
    seen = []
    for i, dets in enumerate(frames):
        seen = tracker.update(dets, t0 + i / FPS, JUMP)
    return seen


def test_slow_disk_speed():
    rng = np.random.default_rng(0)
    tr = CentroidTracker(TrackingConfig())
    frames = [[det(100 + rng.uniform(-1, 1), 50 + 0.5 * i + rng.uniform(-1, 1))]
              for i in range(60)]
    seen = run(tr, frames)
    assert len(tr.tracks) == 1
    vy = seen[0].velocity()[1]
    assert abs(vy - 15) < 3


def test_stopped_disk_keeps_track_and_reads_zero():
    tr = CentroidTracker(TrackingConfig())
    frames = [[det(100, 50 + 3 * i)] for i in range(30)]
    frames += [[det(100, 50 + 3 * 29)] for _ in range(60)]
    ids = set()
    for i, dets in enumerate(frames):
        for t in tr.update(dets, i / FPS, JUMP):
            ids.add(t.id)
    assert len(ids) == 1
    v = tr.tracks[0].velocity()
    assert np.hypot(*v) < 2


def test_vanish_and_relink():
    tr = CentroidTracker(TrackingConfig())
    seen = run(tr, [[det(100, 100)]] * 10)
    track = seen[0]
    track.label = "yellow"
    track.seen_locked = True
    run(tr, [[]] * 15, t0=10 / FPS)
    seen = run(tr, [[det(100, 100)]], t0=25 / FPS)
    assert seen[0].id == track.id and seen[0] is track
    assert seen[0].label == "yellow" and seen[0].seen_locked


def test_expires_after_max_missed_s():
    tr = CentroidTracker(TrackingConfig())
    first = run(tr, [[det(100, 100)]] * 10)[0]
    run(tr, [[]] * 33, t0=10 / FPS)          # 1.1 s absent
    assert tr.tracks == []
    seen = run(tr, [[det(100, 100)]], t0=43 / FPS)
    assert seen[0].id != first.id


def test_two_disks_side_by_side_keep_ids():
    tr = CentroidTracker(TrackingConfig())
    gap = 2.2 * 2 * R
    ids = None
    for i in range(40):
        seen = tr.update([det(100, 50 + 2 * i), det(100 + gap, 50 + 2 * i)], i / FPS, JUMP)
        cur = {round(t.pos[0]): t.id for t in seen}
        if ids is None:
            ids = cur
        assert cur == ids


def test_velocity_window_fits_only_recent_points():
    tr = CentroidTracker(TrackingConfig())
    frames = [[det(100, 50)] for _ in range(20)]                 # stopped
    frames += [[det(100, 50 + 4 * i)] for i in range(1, 11)]     # then 120 px/s
    (track,) = run(tr, frames)
    assert track.velocity()[1] < 100                             # full window lags
    assert track.velocity(0.2, window_s=0.3)[1] == pytest.approx(120, abs=1)
    assert track.velocity(0.5, window_s=0.3) is None             # span too short
