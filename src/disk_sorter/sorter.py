"""Per-frame pipeline: detect -> track -> learn belt -> classify at the line -> gates.

Gates are opened from observed disk positions along the belt (in mm), never from belt
speed, so slow belts and stops are handled by watching the disk arrive. Has no camera
or GUI so it can be driven by synthetic frames in tests.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .calibration import BeltCalibration, BeltFrame
from .classification import UNKNOWN, Classifier
from .config import Config
from .detection import detect
from .gates import DiskState, gate_mask
from .serial_out import SerialOut
from .tracking import CentroidTracker, Track

DEFAULT_R_PX = 20   # match radius before anything is known about the disks


@dataclass
class SortEvent:
    track: Track
    label: str
    distance: float
    gate: int | None
    taught: bool


class Sorter:
    def __init__(self, cfg: Config, classifier: Classifier, out: SerialOut | None = None):
        self.cfg = cfg
        self.classifier = classifier
        self.out = out if out is not None else SerialOut("", heartbeat_s=cfg.gates.heartbeat_s)
        self.calibration = BeltCalibration(cfg.tracking, cfg.detection)
        self.tracker = CentroidTracker(cfg.tracking)
        self.teach_label: str | None = None   # when set, crossing disks are taught, not sorted
        self.detections = []
        self.belt: BeltFrame | None = None
        self.mask = 0
        self.conflicts: list[int] = []

    def reset_learning(self):
        """Forget the learned scale/direction and every track (e.g. after a remount)."""
        self.calibration.reset()
        self.tracker.reset()
        self.belt = None
        self.mask, self.conflicts = 0, []

    def gate_of(self, label: str | None) -> int | None:
        return self.cfg.gates.routes.get(label) if label else None

    def process(self, frame, t) -> list[SortEvent]:
        """Handle one frame captured at time t (seconds). Returns SortEvents."""
        tc, gc = self.cfg.tracking, self.cfg.gates
        cal = self.calibration
        self.detections = detect(frame, self.cfg.detection,
                                 cal.radius_px if cal.locked else None)
        scale = cal.radius_px or (float(np.median([d[2] for d in self.detections]))
                                  if self.detections else DEFAULT_R_PX)
        known = {id(tr) for tr in self.tracker.tracks}
        seen = self.tracker.update(self.detections, t, tc.max_jump * 2 * scale)
        for tr in seen:
            if id(tr) not in known:
                tr.seen_locked = cal.locked
        live = [tr for tr in seen if not tr.done]

        # Learn scale and direction from disks upstream of the first gate.
        belt = cal.frame(frame.shape)
        learn_before = gc.positions_mm[0] - tc.disk_diameter_mm
        for tr in live:
            if tr.contributed or np.hypot(*tr.displacement) < 2 * tr.radius:
                continue
            if belt is None or belt.s_mm(*tr.pos) < learn_before:
                cal.add(tr.radius, tr.displacement)
                tr.contributed = True
        self.belt = belt = cal.frame(frame.shape)

        events = []
        if belt is not None:
            r_mm = tc.disk_diameter_mm / 2
            for tr in live:
                s = belt.s_mm(*tr.pos)
                if not tr.classified and s >= tc.classify_mm:
                    tr.classified = True
                    if tr.seen_locked and belt.s_mm(*tr.first[1:]) < tc.classify_mm:
                        events.append(self._classify(tr))
                if s - r_mm > gc.positions_mm[-1] + gc.hold_mm:
                    tr.done = True
            disks = []
            for tr in self.tracker.tracks:
                if not tr.classified or tr.done or t - tr.last_seen > tc.max_missed_s:
                    continue
                v = tr.velocity()
                v_mm_s = 0.0 if v is None else float(np.dot(v, belt.u)) / belt.px_per_mm
                disks.append(DiskState(belt.s_mm(*tr.pos), v_mm_s, r_mm,
                                       self.gate_of(tr.label)))
            self.mask, self.conflicts = gate_mask(disks, gc)
        else:
            self.mask, self.conflicts = 0, []
        self.out.set_gates(self.mask, t)
        return events

    def _classify(self, tr: Track) -> SortEvent:
        # The newest sample is from this frame, already past the line.
        labs = list(tr.labs)
        lab = np.mean(labs[:-1] if len(labs) > 1 else labs, axis=0)
        if self.teach_label:
            self.classifier.teach([lab], self.teach_label)
            return SortEvent(tr, self.teach_label, 0.0, None, True)
        label, d = self.classifier.classify(lab)
        tr.label = label
        return SortEvent(tr, label, d, self.gate_of(label), False)


__all__ = ["Sorter", "SortEvent", "UNKNOWN"]
