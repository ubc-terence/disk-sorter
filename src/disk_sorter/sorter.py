"""Per-frame pipeline: detect -> track -> classify on line crossing -> send.

Has no camera or GUI so it can be driven by synthetic frames in tests.
"""
from dataclasses import dataclass

from .classification import UNKNOWN, Classifier
from .config import Config
from .detection import detect
from .serial_out import SerialOut
from .tracking import CentroidTracker, Track


@dataclass
class SortEvent:
    track: Track
    label: str
    distance: float
    speed_mm_s: float | None
    message: str | None      # what was sent; None when the disk was used for teaching


class Sorter:
    def __init__(self, cfg: Config, classifier: Classifier, out: SerialOut | None = None):
        self.cfg = cfg
        self.classifier = classifier
        self.out = out or SerialOut("")
        self.tracker = CentroidTracker(cfg.tracking)
        self.teach_label: str | None = None   # when set, crossing disks are taught, not sorted
        self.detections = []

    def process(self, frame, t):
        """Handle one frame captured at time t (seconds). Returns SortEvents."""
        self.detections = detect(frame, self.cfg.detection)
        events = []
        for tr in self.tracker.update(self.detections, t, frame.shape):
            lab = tr.mean_lab
            speed = self.tracker.speed_mm_s(tr)
            if speed is not None and speed <= 0:
                speed = None
            if self.teach_label:
                self.classifier.teach([lab], self.teach_label)
                events.append(SortEvent(tr, self.teach_label, 0.0, speed, None))
                continue
            label, d = self.classifier.classify(lab)
            msg = self.out.send(self.classifier.class_code(label), speed)
            events.append(SortEvent(tr, label, d, speed, msg))
        return events


__all__ = ["Sorter", "SortEvent", "UNKNOWN"]
