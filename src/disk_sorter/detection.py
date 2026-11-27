"""Find disks with HoughCircles and sample the Lab colour of each centre."""
import cv2
import numpy as np

from .config import DetectionConfig


def edge_image(bgr, channel="gray"):
    """Single-channel image for HoughCircles: brightness, or colour saturation."""
    if channel == "chroma":
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
        chroma = np.hypot(lab[..., 1] - 128, lab[..., 2] - 128)
        return np.clip(chroma * 2, 0, 255).astype(np.uint8)
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)


def detect_circles(bgr, cfg: DetectionConfig, learned_r=None):
    """Return a list of (x, y, r) integer circles.

    radius="manual" searches min_r..max_r. "auto" searches search_min_r..min(h, w)//4 and,
    once learned_r is known, keeps only circles within learned_r * (1 +/- radius_tol).
    """
    gray = cv2.medianBlur(edge_image(bgr, cfg.channel), cfg.blur)
    if cfg.radius == "auto":
        min_r, max_r = cfg.search_min_r, min(gray.shape[:2]) // 4
        min_dist = 1.5 * learned_r if learned_r else cfg.search_min_r * 2
    else:
        min_r, max_r, min_dist = cfg.min_r, cfg.max_r, cfg.min_dist
    circles = cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, dp=cfg.dp,
                               minDist=min_dist, param1=cfg.param1,
                               param2=cfg.param2, minRadius=min_r, maxRadius=max_r)
    if circles is None:
        return []
    found = [(int(x), int(y), int(r)) for x, y, r in np.round(circles[0]).astype(int)]
    if cfg.radius == "auto" and learned_r:
        lo, hi = learned_r * (1 - cfg.radius_tol), learned_r * (1 + cfg.radius_tol)
        found = [c for c in found if lo <= c[2] <= hi]
    return found


def to_lab(bgr):
    """Convert once per frame; centre_lab() then reads from the result."""
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)


def centre_lab(lab_img, x, y, r, centre_frac=0.5):
    """Mean Lab (L 0-100, a/b centred on 0) of the disk's centre region."""
    rr = max(1, int(r * centre_frac))
    h, w = lab_img.shape[:2]
    x0, y0, x1, y1 = max(0, x - rr), max(0, y - rr), min(w, x + rr + 1), min(h, y + rr + 1)
    roi = lab_img[y0:y1, x0:x1]
    mask = np.zeros(roi.shape[:2], np.uint8)
    cv2.circle(mask, (x - x0, y - y0), rr, 255, -1)
    L, a, b = cv2.mean(roi, mask=mask)[:3]
    return np.array([L * 100 / 255, a - 128, b - 128])


def detect(bgr, cfg: DetectionConfig, learned_r=None):
    """Return [(x, y, r, lab)] for every disk in the frame."""
    lab_img = to_lab(bgr)
    return [(x, y, r, centre_lab(lab_img, x, y, r, cfg.centre_frac))
            for x, y, r in detect_circles(bgr, cfg, learned_r)]
