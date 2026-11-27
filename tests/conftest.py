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
    c.tracking.direction = "down"  # the current tracker cannot learn it yet
    return c
