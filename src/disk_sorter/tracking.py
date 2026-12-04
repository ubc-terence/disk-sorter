"""Centroid tracking: follows each disk from frame to frame.

Time-based throughout: velocity is fitted over a time window, tracks expire
after a time without detections, and a disk that briefly vanishes (or stops)
is re-linked to its old track, so identity and label survive.
"""
from collections import deque
from dataclasses import dataclass, field
from itertools import count

import numpy as np

from .config import TrackingConfig

# A lost track is predicted this long after it was last seen, then looked for where it
# stopped. On the rig fast disks dropped out for up to ~8 frames (0.27 s) near the line.
PREDICT_CAP_S = 0.4
MOVING_PX_S = 30.0    # belt faster than this (1 px a frame) counts as moving
BEHIND_PX = 10.0      # how far behind its last place a disk may be matched (jitter)
HISTORY = 60          # radii/labs kept per track (~2 s at 30 fps); a stopped disk can't grow them


@dataclass
class Track:
    id: int
    points: deque = field(default_factory=deque)   # (t, x, y), within speed_window_s, >= 2 kept
    first: tuple = (0.0, 0.0, 0.0)                 # (t, x, y) of the first detection
    radii: deque = field(default_factory=lambda: deque(maxlen=HISTORY))
    labs: deque = field(default_factory=lambda: deque(maxlen=HISTORY))
    last_seen: float = 0.0
    label: str | None = None
    classified: bool = False
    contributed: bool = False
    done: bool = False
    seen_locked: bool = False                       # set by the sorter; survives re-linking
    keep_until: float | None = None                 # set by the sorter: kept unseen until
                                                    # then (a disk on its way to the gates)
    left_search: bool = False                       # set by the sorter: lost leaving the
                                                    # searched area, so never matched again

    @property
    def pos(self):
        return self.points[-1][1:]

    @property
    def radius(self):
        return float(np.median(self.radii))

    @property
    def mean_lab(self):
        """Mean centre colour over the kept samples: what the disk is classified by.

        The sorter classifies on the frame a disk crosses the classify line, so all but
        (at most) that newest sample were taken upstream of the line."""
        return np.mean(self.labs, axis=0)

    @property
    def displacement(self):
        return self.pos[0] - self.first[1], self.pos[1] - self.first[2]

    def velocity(self, min_span_s=0.3, window_s=None):
        """(vx, vy) in px/s, least squares over the windowed points; None if too short.

        window_s, if given, fits only the points within window_s of the newest one."""
        if len(self.points) < 2:
            return None
        t, x, y = np.array(self.points, dtype=float).T
        if window_s is not None:
            keep = t >= t[-1] - window_s - 1e-9
            t, x, y = t[keep], x[keep], y[keep]
        if len(t) < 2 or np.ptp(t) < min_span_s:
            return None
        t = t - t[0]
        return float(np.polyfit(t, x, 1)[0]), float(np.polyfit(t, y, 1)[0])

    def predict(self, t, fallback_velocity=None):
        """Position at time t; extrapolation stops PREDICT_CAP_S after last_seen. A track
        too young to have a speed of its own moves at fallback_velocity (the belt's)."""
        x, y = self.pos
        v = self.velocity()
        if v is None:
            v = fallback_velocity
        if v is None:
            return x, y
        dt = min(t, self.last_seen + PREDICT_CAP_S) - self.points[-1][0]
        return x + v[0] * dt, y + v[1] * dt


class CentroidTracker:
    def __init__(self, cfg: TrackingConfig):
        self.cfg = cfg
        self.tracks: list[Track] = []
        self._ids = count(1)

    def reset(self):
        self.tracks = []
        self._ids = count(1)

    def _add(self, tr, t, det):
        x, y, r, lab = det
        tr.points.append((t, x, y))
        while len(tr.points) > 2 and t - tr.points[0][0] > self.cfg.speed_window_s:
            tr.points.popleft()
        tr.radii.append(r)
        tr.labs.append(lab)
        tr.last_seen = t

    def update(self, detections, t, max_jump_px: float, belt_velocity=None):
        """Feed one frame of [(x, y, r, lab)]; return the tracks seen this frame.
        belt_velocity (px/s), if known, predicts tracks too young for a speed of their
        own: a fast disk crosses the view in about 0.5 s, and its own fit needs 0.3 s."""
        self.tracks = [tr for tr in self.tracks if t - tr.last_seen <= self.cfg.max_missed_s
                       or (tr.keep_until is not None and t <= tr.keep_until)]
        # A disk is also looked for where it was last seen (a belt that stopped while
        # it was lost), but on a moving belt not behind there: on the rig the next fast
        # disk entering behind a lost one took over its track.
        bv = belt_velocity
        speed = float(np.hypot(*bv)) if bv is not None else 0.0
        ux, uy = (bv[0] / speed, bv[1] / speed) if speed > MOVING_PX_S else (0.0, 0.0)
        pairs = []
        for ti, tr in enumerate(self.tracks):
            if tr.left_search:
                continue             # the next disk reaching that edge is not this one
            px, py = tr.predict(t, belt_velocity)
            lx, ly = tr.pos
            for di, (x, y, _, _) in enumerate(detections):
                d = np.hypot(x - px, y - py)
                if (x - lx) * ux + (y - ly) * uy >= -BEHIND_PX:
                    d = min(d, np.hypot(x - lx, y - ly))
                if d <= max_jump_px:
                    pairs.append((d, ti, di))
        matched_t, matched_d, seen = set(), set(), []
        for _, ti, di in sorted(pairs):
            if ti in matched_t or di in matched_d:
                continue
            matched_t.add(ti)
            matched_d.add(di)
            tr = self.tracks[ti]
            self._add(tr, t, detections[di])
            seen.append(tr)
        for di, det in enumerate(detections):
            if di not in matched_d:
                tr = Track(next(self._ids), first=(t, det[0], det[1]))
                self._add(tr, t, det)
                self.tracks.append(tr)
                seen.append(tr)
        return seen
