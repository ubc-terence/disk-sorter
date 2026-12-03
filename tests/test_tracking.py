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


FAST = (0.0, -1290.0)        # px/s up the image: ~43 px a frame, as on the rig


def test_young_track_follows_the_belt_not_the_disk_behind_it():
    """A one-frame-old track has no speed of its own. Matched to its last position it
    grabbed the next disk coming in behind (25 px back) instead of itself (43 px on),
    mixing two disks' colours."""
    tr = CentroidTracker(TrackingConfig())
    (a,) = tr.update([det(100, 300)], 0.0, JUMP, FAST)
    seen = tr.update([det(100, 257), det(100, 325)], 1 / FPS, JUMP, FAST)
    assert a.pos == (100, 257)
    assert {s.id for s in seen} == {a.id, a.id + 1}


def test_disk_missed_for_a_quarter_second_relinks_at_belt_speed():
    tr = CentroidTracker(TrackingConfig())
    v = (0.0, -900.0)                    # 30 px a frame
    for i in range(3):
        (a,) = tr.update([det(100, 600 - 30 * i)], i / FPS, JUMP, v)
    for i in range(3, 11):               # 8 frames without a detection
        tr.update([], i / FPS, JUMP, v)
    (b,) = tr.update([det(100, 600 - 30 * 11)], 11 / FPS, JUMP, v)
    assert b is a


def test_moving_belt_never_matches_a_disk_behind_a_lost_one():
    """A fast disk drops out; the next one enters close behind where it was last seen.
    On a moving belt that can't be the same disk (belts don't run backwards), so it
    must get its own track, leaving the lost one to be found again further on."""
    tr = CentroidTracker(TrackingConfig())
    v = (0.0, 650.0)                     # down the image, ~22 px a frame
    for i in range(4):
        (a,) = tr.update([det(100, 20 + 22 * i)], i / FPS, JUMP, v)
    tr.update([], 4 / FPS, JUMP, v)
    (b,) = tr.update([det(100, 40)], 5 / FPS, JUMP, v)    # 46 px behind a's last place
    assert b is not a
    (c, ) = [s for s in tr.update([det(100, 62), det(100, 20 + 22 * 7)], 6 / FPS, JUMP, v)
             if s is a]
    assert c.pos == (100, 20 + 22 * 7)


def test_stopped_belt_still_finds_a_disk_where_it_was():
    tr = CentroidTracker(TrackingConfig())
    for i in range(10):
        (a,) = tr.update([det(100, 100)], i / FPS, JUMP, (0.0, 0.0))
    tr.update([], 10 / FPS, JUMP, (0.0, 0.0))
    (b,) = tr.update([det(98, 96)], 11 / FPS, JUMP, (0.0, 0.0))
    assert b is a
