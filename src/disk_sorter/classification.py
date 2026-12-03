"""Nearest-neighbour colour classifier over taught Lab samples."""
import json
from itertools import combinations
from pathlib import Path

import numpy as np

UNKNOWN = "unknown"


class Classifier:
    def __init__(self, classes, l_weight=0.5, ab_weight=1.0, unknown_threshold=20.0):
        self.classes = list(classes)
        self.weights = np.array([l_weight, ab_weight, ab_weight])
        self.unknown_threshold = unknown_threshold
        self.labs = np.empty((0, 3))
        self.labels: list[str] = []
        self._batches: list[int] = []   # sizes of each teach, for undo

    def distance(self, p, q):
        d = np.asarray(p) - np.asarray(q)
        return float(np.sqrt(np.sum(self.weights * d ** 2, axis=-1)))

    def teach(self, labs, label):
        if label not in self.classes:
            raise ValueError(f"unknown class {label!r}")
        labs = np.atleast_2d(np.asarray(labs, float)).reshape(-1, 3)
        if len(labs) == 0:
            return 0
        self.labs = np.vstack([self.labs, labs])
        self.labels += [label] * len(labs)
        self._batches.append(len(labs))
        return len(labs)

    def undo(self):
        """Remove the most recent teach. Returns the number of samples removed."""
        if not self._batches:
            return 0
        n = self._batches.pop()
        self.labs, self.labels = self.labs[:-n], self.labels[:-n]
        return n

    def clear(self):
        self.labs, self.labels, self._batches = np.empty((0, 3)), [], []

    def nearest(self, lab):
        """(label, distance) of the nearest sample, or (None, inf) if untaught."""
        if not self.labels:
            return None, float("inf")
        d = np.sqrt(np.sum(self.weights * (self.labs - lab) ** 2, axis=1))
        i = int(np.argmin(d))
        return self.labels[i], float(d[i])

    def classify(self, lab):
        """(label, distance); label is UNKNOWN when nothing is close enough."""
        label, d = self.nearest(lab)
        if label is None or d > self.unknown_threshold:
            return UNKNOWN, d
        return label, d

    def class_code(self, label):
        """1-based class number for the serial protocol; 0 means unknown."""
        return self.classes.index(label) + 1 if label in self.classes else 0

    def counts(self):
        return {c: self.labels.count(c) for c in self.classes}

    def separation(self):
        """Spread within each class and the closest gap between classes.

        If a class's spread approaches its gap to another class, the two will be
        confused; the unknown threshold should sit between the two numbers. Vectorised:
        the overlay shows it every frame, and pair by pair it took 13 ms at 125 samples.
        """
        labels = np.array(self.labels)
        groups = {c: self.labs[labels == c] for c in self.classes} if self.labels else \
            {c: self.labs[:0] for c in self.classes}
        spread = {c: float(np.sqrt((self.weights * (g - g.mean(axis=0)) ** 2).sum(1)).max())
                  for c, g in groups.items() if len(g)}
        gaps = {}
        for a, b in combinations(self.classes, 2):
            ga, gb = groups[a], groups[b]
            if len(ga) and len(gb):
                d = (self.weights * (ga[:, None, :] - gb[None, :, :]) ** 2).sum(-1)
                gaps[(a, b)] = float(np.sqrt(d.min()))
        return spread, gaps

    def save(self, path):
        data = {"classes": self.classes,
                "samples": [{"label": l, "lab": [round(v, 2) for v in lab]}
                            for lab, l in zip(self.labs.tolist(), self.labels)]}
        Path(path).write_text(json.dumps(data, indent=1))

    def load(self, path):
        """Load samples saved by save(); samples for classes no longer configured are skipped."""
        path = Path(path)
        if not path.exists():
            return 0
        data = json.loads(path.read_text())
        self.clear()
        kept = [s for s in data["samples"] if s["label"] in self.classes]
        for s in kept:
            self.teach([s["lab"]], s["label"])
        self._batches = [len(kept)] if kept else []
        return len(kept)
