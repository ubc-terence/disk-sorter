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


def in_radius_band(r, learned_r, cfg: DetectionConfig):
    """True if radius r is within learned_r * (1 +/- radius_tol)."""
    return learned_r * (1 - cfg.radius_tol) <= r <= learned_r * (1 + cfg.radius_tol)


# Circles whose centres are closer than this many radii are one disk. Touching disks are
# 2 radii apart; a fast disk smeared to ~1.5 diameters gets two fits ~1 radius apart.
SAME_DISK = 1.5


def drop_nested(circles):
    """Keep one circle per disk. A real disk's top face, side wall and shadow each give a
    circular edge, so HoughCircles returns several near-concentric circles per disk
    (7-9 on the rig before the belt locks, when min_dist is small). Solid disks can't
    sit inside each other, so a circle whose centre lies inside a stronger one is a
    duplicate, and so is one closer than SAME_DISK radii (two fits on one blurred disk).
    HoughCircles lists circles strongest first; the first one is kept."""
    kept = []
    for x, y, r in circles:
        if all((x - kx) ** 2 + (y - ky) ** 2 >= (SAME_DISK * max(r, kr)) ** 2
               for kx, ky, kr in kept):
            kept.append((x, y, r))
    return kept


RIM_POINTS = 72          # samples round the rim
RIM_SLACK_PX = 3         # radius error allowed when looking for the edge
RIM_MIN_GRAD = 20.0      # Sobel magnitude that counts as an edge
RIM_MAX_ANGLE = 30.0     # edge must face along the radius within this many degrees


def rim_support(gray, x, y, r):
    """Fraction of points round the circle (x, y, r) that sit on a strong edge facing
    along the radius. A real disk's outline scores high all the way round; a circle
    HoughCircles assembles from straight lines or texture only scores on a few arcs.
    Points outside the frame count as misses, so a circle mostly off the frame (where a
    few on-screen points would otherwise decide) scores low; a disk is found once most
    of it has entered the view. Gradients are computed only round this circle."""
    h, w = gray.shape[:2]
    m = r + RIM_SLACK_PX + 4
    x0, y0, x1, y1 = max(0, x - m), max(0, y - m), min(w, x + m + 1), min(h, y + m + 1)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    g = cv2.GaussianBlur(gray[y0:y1, x0:x1], (5, 5), 0).astype(np.float32)
    gx, gy = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    t = np.linspace(0, 2 * np.pi, RIM_POINTS, endpoint=False)
    c, s = np.cos(t), np.sin(t)
    px, py = x + r * c, y + r * s
    inside = (px >= 0) & (px < w) & (py >= 0) & (py < h)
    hit = np.zeros(RIM_POINTS, bool)
    min_cos = np.cos(np.radians(RIM_MAX_ANGLE))
    for off in range(-RIM_SLACK_PX, RIM_SLACK_PX + 1):
        qx = np.clip(np.round(x + (r + off) * c).astype(int) - x0, 0, x1 - x0 - 1)
        qy = np.clip(np.round(y + (r + off) * s).astype(int) - y0, 0, y1 - y0 - 1)
        vx, vy = gx[qy, qx], gy[qy, qx]
        mag = np.hypot(vx, vy)
        hit |= (mag > RIM_MIN_GRAD) & (np.abs(vx * c + vy * s) > min_cos * mag)
    return float((hit & inside).mean())


MAX_EDGES = 0.05         # fraction of the searched pixels


class ViewTooBusy(Exception):
    """The image has too many edges to search: something is blocking the camera."""


def check_edges(gray, cfg: DetectionConfig):
    """Raise ViewTooBusy if the edges HoughCircles would vote from (the same Canny
    thresholds) fill more than MAX_EDGES of the image. Its time grows faster than the
    edge count: on the rig a sleeve over the belt (17% edges) took 5.6 s and froze the
    program; clear belt is 0.3%, the busiest frame with disks 2%."""
    edges = cv2.countNonZero(cv2.Canny(gray, max(1, cfg.param1 / 2), cfg.param1))
    if edges > MAX_EDGES * gray.size:
        raise ViewTooBusy(f"{edges / gray.size:.0%} of the view is edges")


def detect_circles(bgr, cfg: DetectionConfig, learned_r=None, filter_radius=True):
    """Return a list of (x, y, r) integer circles.

    radius="manual" searches min_r..max_r. "auto" always searches the wide range
    search_min_r..min(h, w)//4; once learned_r is known, min_dist becomes 1.5 * learned_r
    and (unless filter_radius is False) only circles within learned_r * (1 +/- radius_tol)
    are kept.
    """
    channels = ("gray", "chroma") if cfg.channel == "both" else (cfg.channel,)
    images = [cv2.medianBlur(edge_image(bgr, ch), cfg.blur) for ch in channels]
    for img in images:
        check_edges(img, cfg)
    h, w = images[0].shape[:2]
    if cfg.radius == "auto":
        min_r, max_r = cfg.search_min_r, min(h, w) // 4
        min_dist = 1.5 * learned_r if learned_r else cfg.search_min_r * 2
    else:
        min_r, max_r, min_dist = cfg.min_r, cfg.max_r, cfg.min_dist
    raw, source = [], {}
    for img in images:
        circles = cv2.HoughCircles(img, cv2.HOUGH_GRADIENT, dp=cfg.dp,
                                   minDist=min_dist, param1=cfg.param1,
                                   param2=cfg.param2, minRadius=min_r, maxRadius=max_r)
        if circles is not None:
            for x, y, r in np.round(circles[0]).astype(int):
                c = (int(x), int(y), int(r))
                raw.append(c)
                source.setdefault(c, img)
    # "both": a disk either channel finds, once. On the rig, dark blue and purple are as
    # bright as the green belt (gray found them in 0-60% of fast frames, chroma 86-100%)
    # while glare washes yellow out to white, which only gray sees.
    found = drop_nested(raw)
    # After de-duplication, so only the few survivors are scored; measured on the rig this
    # order also removes more background (2.0 vs 5.7 hits/frame) with no disk lost.
    if cfg.min_rim > 0:
        found = [c for c in found if rim_support(source[c], *c) >= cfg.min_rim]
    if cfg.radius == "auto" and learned_r and filter_radius:
        found = [c for c in found if in_radius_band(c[2], learned_r, cfg)]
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


def detect(bgr, cfg: DetectionConfig, learned_r=None, filter_radius=True):
    """Return [(x, y, r, lab)] for every disk in the frame (or in cfg.region of it);
    x, y are always whole-frame pixels."""
    x0 = y0 = 0
    if cfg.region:
        x0, y0, x1, y1 = cfg.region
        h, w = bgr.shape[:2]
        bgr = bgr[y0:y1, x0:x1]
        if bgr.size == 0:
            raise ValueError(f"[detection] region {cfg.region} is outside the camera image "
                             f"({w}x{h})")
    lab_img = to_lab(bgr)
    return [(x + x0, y + y0, r, centre_lab(lab_img, x, y, r, cfg.centre_frac))
            for x, y, r in detect_circles(bgr, cfg, learned_r, filter_radius)]
