"""Centroid tracking so each physical disk triggers exactly once.

A track follows one disk from frame to frame. When its centre crosses the
trigger line (in the direction of travel) it fires once. The track's averaged
Lab colour is classified at that moment, and its speed is reported in mm/s,
using the known disk diameter as the scale so camera height doesn't matter.
"""
from collections import deque
from dataclasses import dataclass, field
from itertools import count

import numpy as np

from .config import TrackingConfig

HISTORY = 8   # positions used for the velocity estimate


@dataclass
class Track:
    id: int
    points: deque = field(default_factory=lambda: deque(maxlen=HISTORY))  # (t, x, y)
    radii: list = field(default_factory=list)
    labs: list = field(default_factory=list)
    missed: int = 0
    triggered: bool = False

    @property
    def pos(self):
        return self.points[-1][1:]

    @property
    def radius(self):
        return float(np.mean(self.radii))

    @property
    def mean_lab(self):
        return np.mean(self.labs, axis=0)

    def velocity(self):
        """(vx, vy) in px/s from a least-squares fit of recent positions."""
        if len(self.points) < 2:
            return None
        t, x, y = np.array(self.points).T
        if np.ptp(t) <= 0:
            return None
        t = t - t[0]
        return float(np.polyfit(t, x, 1)[0]), float(np.polyfit(t, y, 1)[0])

    def predict(self, t):
        v = self.velocity()
        x, y = self.pos
        if v is None:
            return x, y
        dt = t - self.points[-1][0]
        return x + v[0] * dt, y + v[1] * dt


_AXIS = {"down": (1, 1), "up": (1, -1), "right": (0, 1), "left": (0, -1)}


class CentroidTracker:
    def __init__(self, cfg: TrackingConfig):
        self.cfg = cfg
        self.axis, self.sign = _AXIS[cfg.direction]
        self.tracks: list[Track] = []
        self._ids = count(1)

    def along(self, x, y):
        """Signed position along the direction of travel."""
        return self.sign * (x, y)[self.axis]

    def line_pixels(self, frame_shape):
        """Pixel coordinate of the trigger line (y for up/down, x for left/right).

        trigger_line is measured from the edge where disks enter the frame.
        """
        extent = frame_shape[1 - self.axis]          # height for y, width for x
        f = self.cfg.trigger_line if self.sign > 0 else 1 - self.cfg.trigger_line
        return f * extent

    def line_along(self, frame_shape):
        return self.sign * self.line_pixels(frame_shape)

    def speed_mm_s(self, track: Track):
        """Speed along the direction of travel in mm/s, or None if not yet known."""
        v = track.velocity()
        if v is None:
            return None
        px_per_mm = 2 * track.radius / self.cfg.disk_diameter_mm
        return self.sign * v[self.axis] / px_per_mm

    def update(self, detections, t, frame_shape):
        """Feed one frame of [(x, y, r, lab)]; return tracks that crossed the line."""
        line = self.line_along(frame_shape)
        pairs = []
        for ti, tr in enumerate(self.tracks):
            px, py = tr.predict(t)
            for di, (x, y, r, _) in enumerate(detections):
                d = np.hypot(x - px, y - py)
                if d <= self.cfg.max_jump_px:
                    pairs.append((d, ti, di))
        matched_t, matched_d, crossed = set(), set(), []
        for _, ti, di in sorted(pairs):
            if ti in matched_t or di in matched_d:
                continue
            matched_t.add(ti)
            matched_d.add(di)
            tr = self.tracks[ti]
            x, y, r, lab = detections[di]
            before = self.along(*tr.pos)
            tr.points.append((t, x, y))
            tr.radii.append(r)
            tr.labs.append(lab)
            tr.missed = 0
            if not tr.triggered and before < line <= self.along(x, y):
                tr.triggered = True
                crossed.append(tr)
        for ti, tr in enumerate(self.tracks):
            if ti not in matched_t:
                tr.missed += 1
        self.tracks = [tr for tr in self.tracks if tr.missed <= self.cfg.max_missed]
        for di, (x, y, r, lab) in enumerate(detections):
            if di not in matched_d:
                tr = Track(next(self._ids))
                tr.points.append((t, x, y))
                tr.radii.append(r)
                tr.labs.append(lab)
                self.tracks.append(tr)
        return crossed
