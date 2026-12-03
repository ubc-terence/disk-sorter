"""Learn disk radius and belt direction from moving disks; map pixels to mm."""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from statistics import median

from .config import DetectionConfig, TrackingConfig

_NAMED_ANGLES = {"right": 0.0, "down": 90.0, "left": 180.0, "up": 270.0}
# A recent disk agrees with the lock if its radius is within this fraction of the learned
# radius and its direction within this many degrees of the learned direction.
AGREE_RADIUS_TOL = 0.15     # rig: blue reads ~10% bigger than yellow and purple
AGREE_ANGLE_DEG = 15.0


@dataclass(frozen=True)
class BeltFrame:
    centre: tuple[float, float]
    u: tuple[float, float]
    px_per_mm: float

    def s_mm(self, x: float, y: float) -> float:
        """Signed distance along the belt from the centre, in mm."""
        dx, dy = x - self.centre[0], y - self.centre[1]
        return (dx * self.u[0] + dy * self.u[1]) / self.px_per_mm

    def point(self, s_mm: float, across_mm: float = 0.0) -> tuple[float, float]:
        """Pixel position at s_mm along and across_mm across the belt."""
        px = self.px_per_mm
        return (
            self.centre[0] + (s_mm * self.u[0] - across_mm * self.u[1]) * px,
            self.centre[1] + (s_mm * self.u[1] + across_mm * self.u[0]) * px,
        )


def _angular_distance(a: float, b: float) -> float:
    d = abs(a - b) % (2 * math.pi)
    return min(d, 2 * math.pi - d)


class BeltCalibration:
    def __init__(self, tcfg: TrackingConfig, dcfg: DetectionConfig):
        self._tcfg = tcfg
        self._pinned_radius: float | None = (
            (dcfg.min_r + dcfg.max_r) / 2 if dcfg.radius == "manual" else None
        )
        self._pinned_angle: float | None = self._parse_direction(tcfg.direction)
        self._radii: deque[float] = deque(maxlen=tcfg.learn_window)
        self._angles: deque[float] = deque(maxlen=tcfg.learn_window)  # radians

    @staticmethod
    def _parse_direction(direction: str | float) -> float | None:
        if isinstance(direction, str):
            if direction == "auto":
                return None
            return _NAMED_ANGLES[direction]
        return float(direction) % 360.0

    def add(self, radius_px: float, displacement: tuple[float, float]) -> None:
        dx, dy = displacement
        if dx == 0 and dy == 0:
            return
        self._radii.append(radius_px)
        self._angles.append(math.atan2(dy, dx))

    def reset(self) -> None:
        self._radii.clear()
        self._angles.clear()

    @property
    def _learned(self) -> bool:
        return len(self._radii) >= self._tcfg.learn_min

    @property
    def locked(self) -> bool:
        radius_ok = self._pinned_radius is not None or self._learned
        direction_ok = self._pinned_angle is not None or self._learned
        return radius_ok and direction_ok

    @property
    def radius_px(self) -> float | None:
        if self._pinned_radius is not None:
            return self._pinned_radius
        return median(self._radii) if self._learned else None

    @property
    def angle_deg(self) -> float | None:
        if self._pinned_angle is not None:
            return self._pinned_angle
        if not self._learned:
            return None
        # Circular medoid: robust to the odd backwards drag and to a remount.
        best = min(
            self._angles,
            key=lambda a: sum(_angular_distance(a, b) for b in self._angles),
        )
        return math.degrees(best) % 360.0

    @property
    def direction(self) -> tuple[float, float] | None:
        angle = self.angle_deg
        if angle is None:
            return None
        rad = math.radians(angle)
        return (math.cos(rad), math.sin(rad))

    @property
    def settled(self) -> bool:
        """Locked, and most of the last learn_min disks agree with the learned values.

        False right after a remount (new height, rotation, or both) until the learned
        values have followed the new disks, including while the median radius sits
        halfway between old and new size. Positions in mm are wrong then, so nothing
        should be routed. One odd disk among the recent ones does not unsettle."""
        if not self.locked:
            return False
        n = self._tcfg.learn_min
        radii, angles = list(self._radii)[-n:], list(self._angles)[-n:]
        if not radii:
            return True                  # both values pinned, nothing learned yet
        radius = None if self._pinned_radius is not None else self.radius_px
        angle = None if self._pinned_angle is not None else math.radians(self.angle_deg)
        tol = math.radians(AGREE_ANGLE_DEG)
        disagree = sum(
            (radius is not None and abs(r - radius) > AGREE_RADIUS_TOL * radius)
            or (angle is not None and _angular_distance(a, angle) > tol)
            for r, a in zip(radii, angles)
        )
        return 2 * disagree <= len(radii)

    @property
    def progress(self) -> tuple[int, int]:
        return (len(self._radii), self._tcfg.learn_min)

    def frame(self, shape) -> BeltFrame | None:
        """Belt frame for an image of the given (h, w, ...) shape, once locked."""
        radius, direction = self.radius_px, self.direction
        if not self.locked or radius is None or direction is None:
            return None
        h, w = shape[0], shape[1]
        return BeltFrame(
            (w / 2, h / 2), direction, 2 * radius / self._tcfg.disk_diameter_mm
        )
