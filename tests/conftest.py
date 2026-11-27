import cv2
import numpy as np
import pytest

from disk_sorter.config import Config

# BGR fill colours for synthetic disks
COLOURS = {
    "yellow": (0, 215, 235),
    "purple": (140, 40, 120),
    "blue": (200, 100, 20),
    "green": (30, 110, 30),     # never taught: should come out "unknown"
}
R = 40          # synthetic disk radius, px
SIZE = (480, 640)


def make_frame(disks, size=SIZE, r=R, gain=1.0, noise=4, seed=0):
    """Grey background with filled circles. disks = [(x, y, colour_name_or_bgr)].

    gain scales the whole image (a crude exposure change); noise is per-pixel sigma.
    """
    img = np.full((*size, 3), 128, np.uint8)
    for x, y, c in disks:
        bgr = COLOURS[c] if isinstance(c, str) else c
        cv2.circle(img, (int(x), int(y)), r, bgr, -1, cv2.LINE_AA)
    img = cv2.GaussianBlur(img, (3, 3), 0).astype(np.float32) * gain
    img += np.random.default_rng(seed).normal(0, noise, img.shape)
    return np.clip(img, 0, 255).astype(np.uint8)


@pytest.fixture
def cfg():
    c = Config()
    c.detection.min_r, c.detection.max_r, c.detection.min_dist = 30, 50, 60
    c.detection.radius = "manual"
    c.tracking.direction = "down"  # pinned with the radius: locked from the first frame
    return c


FPS = 30
_NOISE = {}


def _noise(size, k, sigma=4):
    """A few cached noise fields, as (add, subtract) uint8 pairs for saturating
    arithmetic: drawing fresh float noise per frame dominated test time."""
    key = (size, k % 8, sigma)
    if key not in _NOISE:
        n = np.round(np.random.default_rng(key[1]).normal(0, sigma, (*size, 3)))
        _NOISE[key] = (np.clip(n, 0, 255).astype(np.uint8),
                       np.clip(-n, 0, 255).astype(np.uint8))
    return _NOISE[key]


def belt_axis(angle_deg, size=SIZE):
    """(centre, u, n, entry_px): unit vector along travel, across it, and the distance
    from the centre back to where the axis enters the frame."""
    h, w = size
    a = np.radians(angle_deg)
    u = np.array([np.cos(a), np.sin(a)])
    n = np.array([-u[1], u[0]])
    with np.errstate(divide="ignore"):
        entry = min(w / 2 / abs(u[0]) if u[0] else np.inf,
                    h / 2 / abs(u[1]) if u[1] else np.inf)
    return np.array([w / 2, h / 2]), u, n, entry


def belt_travel(i, px_per_frame, stops=()):
    """Pixels the belt has moved by frame i; it doesn't move in a [start, end) stop."""
    stopped = sum(max(0, min(i, b) - a) for a, b in stops)
    return (i - stopped) * px_per_frame


def belt_layout(disks, angle_deg, travelled, size=SIZE):
    """[(x, y, colour, s_px)] for disks = [(offset_along_px, offset_across_px, colour)].

    offset_along is measured from the frame's entry edge along the belt axis through
    the centre (negative = not yet on screen); s_px is the distance along travel from
    the image centre (the sorter's s, in pixels)."""
    c, u, n, entry = belt_axis(angle_deg, size)
    out = []
    for along, across, colour in disks:
        s_px = along + travelled - entry
        x, y = c + s_px * u + across * n
        out.append((x, y, colour, s_px))
    return out


def belt_frames(disks, angle_deg, r, px_per_frame, frames, size=SIZE, stops=()):
    """Yield (frame, t) at FPS for disks riding a belt at angle_deg (0 = right, 90 = down)."""
    h, w = size
    for i in range(frames):
        img = np.full((*size, 3), 128, np.uint8)
        for x, y, colour, _ in belt_layout(disks, angle_deg,
                                           belt_travel(i, px_per_frame, stops), size):
            if -r < x < w + r and -r < y < h + r:
                cv2.circle(img, (int(round(x)), int(round(y))), r, COLOURS[colour], -1,
                           cv2.LINE_AA)
        plus, minus = _noise(size, i)
        img = cv2.subtract(cv2.add(cv2.GaussianBlur(img, (3, 3), 0), plus), minus)
        yield img, i / FPS
