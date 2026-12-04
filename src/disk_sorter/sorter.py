"""Per-frame pipeline: detect -> track -> learn belt -> classify at the line -> gates.

Gates are opened from observed disk positions along the belt (in mm), never from belt
speed, so slow belts and stops are handled by watching the disk arrive. Has no camera
or GUI so it can be driven by synthetic frames in tests.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .calibration import BeltCalibration, BeltFrame
from .classification import UNKNOWN, Classifier
from .config import Config, GatesConfig, TrackingConfig
from .detection import ViewTooBusy, detect, in_radius_band
from .gates import DiskState, gate_mask
from .serial_out import SerialOut
from .tracking import CentroidTracker, Track

DEFAULT_R_PX = 20   # match radius before anything is known about the disks
# The gate lead also looks at a short recent speed fit, so a disk restarting after a stop
# gets its full lead within ~0.3 s instead of waiting for the speed window to age out.
LEAD_WINDOW_S = 0.3
LEAD_MIN_SPAN_S = 0.2
# A disk teaches the belt only once seen this often: a fast disk seen 2-3 times gives a
# blurred, noisy size, and two of those in a row unsettled the belt on the rig.
LEARN_MIN_DETECTIONS = 5
# Two tracks closer than this many radii (median over shared frames) are one disk.
TWIN_RADII = 1.85


def view_warnings(belt: BeltFrame, shape, tcfg: TrackingConfig,
                  gcfg: GatesConfig, region=None) -> list[str]:
    """Warnings for gates (with their hold) or a classify line the camera can't see, and
    for a classify line outside the searched region ([x0, y0, x1, y1]).

    The belt axis runs through the image centre, so the view reaches the same distance
    upstream and downstream: to where the axis meets the frame edge."""
    h, w = shape[0], shape[1]
    ux, uy = belt.u
    reach_px = min(w / 2 / abs(ux) if ux else float("inf"),
                   h / 2 / abs(uy) if uy else float("inf"))
    extent, r_mm = reach_px / belt.px_per_mm, tcfg.disk_diameter_mm / 2
    out = []
    max_gate = extent - r_mm - gcfg.margin_mm    # the disk must be seen until it has passed
    for g, pos in enumerate(gcfg.positions_mm, 1):
        if pos > max_gate:
            out.append(f"warning: gate {g} at {pos:.0f} mm is outside the view "
                       f"(max {max_gate:.0f} mm)")
    min_line = -(extent - r_mm)                  # the disk must be seen whole before the line
    if tcfg.classify_mm < min_line:
        out.append(f"warning: classify line at {tcfg.classify_mm:.0f} mm is outside the "
                   f"view (min {min_line:.0f} mm)")
    elif region:
        # A disk is found whole a diameter before the line and still seen past it.
        x0, y0, x1, y1 = region
        d = tcfg.disk_diameter_mm
        ends = [belt.point(tcfg.classify_mm + k * d) for k in (-1, 1)]
        if not all(x0 <= x <= x1 and y0 <= y <= y1 for x, y in ends):
            out.append(f"warning: classify line at {tcfg.classify_mm:.0f} mm is not inside "
                       "[detection] region with a disk diameter to spare on each side: "
                       "disks are not classified")
    return out


@dataclass
class SortEvent:
    track: Track
    label: str
    distance: float
    gate: int | None
    taught: bool


# A classified disk that goes unseen (the search ends before the gates) is kept until it
# should have passed the last gate, if it moves at least this fast; plus a little spare.
COAST_MIN_MM_S = 5.0
COAST_SPARE_S = 0.2


class Sorter:
    def __init__(self, cfg: Config, classifier: Classifier, out: SerialOut | None = None):
        self.cfg = cfg
        self.classifier = classifier
        self.out = out if out is not None else SerialOut("", heartbeat_s=cfg.gates.heartbeat_s)
        self.calibration = BeltCalibration(cfg.tracking, cfg.detection)
        self.tracker = CentroidTracker(cfg.tracking)
        self.teach_label: str | None = None   # when set, crossing disks are taught, not sorted
        self.detections = []
        self.seen: list[Track] = []          # tracks detected in the latest frame
        self.belt: BeltFrame | None = None
        self.mask = 0
        self.conflicts: list[int] = []
        self.settled = False                 # locked and recent disks agree with the lock
        self.view_warnings: list[str] = []   # gates / classify line outside the view
        self.view_busy = False               # latest frame not searched: camera blocked
        self.belt_velocity = None            # px/s, from recent disks; predicts young tracks

    def reset_learning(self):
        """Forget the learned scale/direction and every track (e.g. after a remount)."""
        self.calibration.reset()
        self.tracker.reset()
        self.seen = []
        self.belt = None
        self.settled = False
        self.mask, self.conflicts = 0, []
        self.view_warnings = []
        self.belt_velocity = None

    def in_band_radius(self, r: float) -> bool:
        """True if r is the learned disk size (always, until learned or if manual)."""
        cal, dcfg = self.calibration, self.cfg.detection
        if dcfg.radius != "auto" or not cal.locked:
            return True
        return in_radius_band(r, cal.radius_px, dcfg)

    def in_band(self, tr: Track) -> bool:
        """Only in-band tracks are classified and drive the gates; every moving track still
        feeds learning, so a remount to a new height re-converges by itself."""
        return self.in_band_radius(tr.radius)

    def is_taught_colour(self, tr: Track) -> bool:
        """True if the track looks like a taught colour, or nothing is taught yet. Only
        these feed belt learning: fingers moving across the view were read as disks
        going the wrong way and unsettled the belt."""
        if not self.classifier.labels:
            return True
        return self.classifier.classify(tr.mean_lab)[0] != UNKNOWN

    @staticmethod
    def lead_speed_mm_s(tr: Track, belt: BeltFrame) -> float | None:
        """Speed along the belt for the gate lead, mm/s: the larger of the full-window and
        the short recent fit (None if the track is too young for either)."""
        fits = [tr.velocity(), tr.velocity(LEAD_MIN_SPAN_S, LEAD_WINDOW_S)]
        along = [float(np.dot(v, belt.u)) / belt.px_per_mm for v in fits if v is not None]
        return max(along) if along else None

    def _belt_velocity(self, t):
        """Belt velocity in px/s: the learned direction times the median speed along it of
        recently seen in-band disks with a short speed fit. Keeps the last value while no
        disk has one; None until the belt is learned."""
        belt = self.belt
        if belt is None:
            return None
        speeds = [float(np.dot(v, belt.u)) for tr in self.tracker.tracks
                  if t - tr.last_seen < 0.1 and self.in_band(tr)
                  and (v := tr.velocity(LEAD_MIN_SPAN_S / 2, LEAD_WINDOW_S)) is not None]
        if not speeds:
            return self.belt_velocity
        s = float(np.median(speeds))
        return (s * belt.u[0], s * belt.u[1])

    def _twin_of(self, tr: Track, live: list[Track]) -> Track | None:
        """An already-classified track that is really the same disk as tr, or None.

        At speed a disk smears into a capsule and HoughCircles can fit a circle at each
        end, about 1.6 radii apart (rig: 53-59 px at r = 34), which became two tracks
        sorted one frame apart. Solid disks can't be closer than 2 radii, so a classified
        track whose median distance from tr, over the frames both were seen (at least
        2), is under TWIN_RADII radii is tr's twin."""
        r = self.calibration.radius_px or tr.radius
        mine = {round(p[0], 6): p[1:] for p in tr.points}
        for other in live:
            if other is tr or not other.classified:
                continue
            gaps = [math.hypot(x - mine[k][0], y - mine[k][1])
                    for t_, x, y in other.points if (k := round(t_, 6)) in mine]
            if len(gaps) >= 2 and float(np.median(gaps)) < TWIN_RADII * r:
                return other
        return None

    def _mark_left_search(self, shape, belt: BeltFrame, t):
        """Flag tracks lost while leaving the searched area (the region, or the frame):
        one diameter on along the belt is outside it. All disks are lost at that edge, so
        the next one to reach it must start its own track, not take this one over."""
        h, w = shape[:2]
        x0, y0, x1, y1 = self.cfg.detection.region or (0, 0, w, h)
        for tr in self.tracker.tracks:
            if tr.left_search or tr.last_seen >= t:
                continue
            x = tr.pos[0] + belt.u[0] * 2 * tr.radius
            y = tr.pos[1] + belt.u[1] * 2 * tr.radius
            if not (x0 <= x < min(x1, w) and y0 <= y < min(y1, h)):
                tr.left_search = True

    def gate_of(self, label: str | None) -> int | None:
        return self.cfg.gates.routes.get(label) if label else None

    def process(self, frame, t) -> list[SortEvent]:
        """Handle one frame captured at time t (seconds). Returns SortEvents."""
        tc, gc = self.cfg.tracking, self.cfg.gates
        cal = self.calibration
        # Always search wide (only min_dist follows the learned radius): filtering here
        # to the learned size would hide a remounted camera's disks from learning forever.
        try:
            self.detections = detect(frame, self.cfg.detection,
                                     cal.radius_px if cal.locked else None,
                                     filter_radius=False)
            self.view_busy = False
        except ViewTooBusy:
            self.detections, self.view_busy = [], True
        scale = cal.radius_px or (float(np.median([d[2] for d in self.detections]))
                                  if self.detections else DEFAULT_R_PX)
        # Keyed on the track's own id: id(track) is reused once an expired Track is freed.
        known = {tr.id for tr in self.tracker.tracks}
        self.belt_velocity = self._belt_velocity(t)
        seen = self.tracker.update(self.detections, t, tc.max_jump * 2 * scale,
                                   self.belt_velocity)
        for tr in seen:
            if tr.id not in known:
                tr.seen_locked = cal.locked
        self.seen = seen
        live = [tr for tr in seen if not tr.done]

        # Learn scale and direction from disks upstream of the first gate. The frame is
        # taken before this frame's contributions on purpose: the upstream test uses the
        # calibration as it stood, so contributions in this frame can't vet each other
        # (before lock every moving disk counts). A track outside the learned size band
        # counts wherever it is, because its s, measured with the old scale, is wrong.
        # So does every moving disk while unsettled (just remounted): no gate opens then,
        # so no disk is diverted, and the old frame can't tell upstream from downstream.
        belt = cal.frame(frame.shape) if cal.settled else None
        learn_before = gc.positions_mm[0] - tc.disk_diameter_mm
        for tr in live:
            if tr.contributed or np.hypot(*tr.displacement) < 2 * tr.radius:
                continue
            if not self.is_taught_colour(tr):
                continue             # a hand or other object: may still be a disk later
            if len(tr.radii) < LEARN_MIN_DETECTIONS:
                continue             # too few (blurred) sightings for a reliable size
            if belt is not None and np.dot(tr.displacement, belt.u) < 0:
                continue             # going backwards on a settled belt: a jam or a push
            if belt is None or not self.in_band(tr) or belt.s_mm(*tr.pos) < learn_before:
                cal.add(tr.radius, tr.displacement)
                tr.contributed = True
        self.belt = belt = cal.frame(frame.shape)
        if belt is not None:
            self._mark_left_search(frame.shape, belt, t)
        # Unsettled: recent disks disagree with the lock (a remount), so positions in mm
        # are wrong. Disks crossing the line now go unrouted to the end bin.
        self.settled = settled = cal.settled
        self.view_warnings = (view_warnings(belt, frame.shape, tc, gc,
                                            self.cfg.detection.region) if belt else [])

        events = []
        if belt is not None:
            r_mm = tc.disk_diameter_mm / 2
            for tr in live:
                s = belt.s_mm(*tr.pos)
                if not tr.classified and s >= tc.classify_mm:
                    tr.classified = True
                    if self._twin_of(tr, live) is not None:
                        tr.done = True       # second circle on one smeared disk: skip it
                    elif (settled and tr.seen_locked and self.in_band(tr)
                            and belt.s_mm(*tr.first[1:]) < tc.classify_mm):
                        events.append(self._classify(tr))
            disks = []
            for tr in self.tracker.tracks:
                if not tr.classified or tr.done or not self.in_band(tr):
                    continue
                v_mm_s = self.lead_speed_mm_s(tr, belt) or 0.0
                v = max(v_mm_s, 0.0)
                # Unseen since last_seen (the search ends before the gates, or blur):
                # carried on at its own speed, the belt being steady.
                s_seen = belt.s_mm(*tr.pos)
                s = s_seen + v * (t - tr.last_seen)
                # Its centre once every gate has closed behind it.
                passed_mm = max(p + v * o for p, o in zip(gc.positions_mm, gc.out_s)) \
                    + gc.margin_mm + r_mm
                if s > passed_mm:
                    tr.done = True
                    continue
                if v_mm_s > COAST_MIN_MM_S:
                    tr.keep_until = (tr.last_seen + (passed_mm - s_seen) / v_mm_s
                                     + COAST_SPARE_S)
                disks.append(DiskState(s, v_mm_s, r_mm, self.gate_of(tr.label)))
            self.mask, self.conflicts = gate_mask(disks, gc) if settled else (0, [])
        else:
            self.mask, self.conflicts = 0, []
        self.out.set_gates(self.mask, t)
        return events

    def _classify(self, tr: Track) -> SortEvent:
        lab = tr.mean_lab
        if self.teach_label:
            self.classifier.teach([lab], self.teach_label)
            return SortEvent(tr, self.teach_label, 0.0, None, True)
        label, d = self.classifier.classify(lab)
        tr.label = label
        return SortEvent(tr, label, d, self.gate_of(label), False)


__all__ = ["Sorter", "SortEvent", "UNKNOWN"]
