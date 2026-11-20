"""Webcam colour sorter for small coin-like disks (starter, single file).

Detects disks with HoughCircles, takes the mean Lab colour of each disk's
centre and classifies it by nearest neighbour against taught samples.

Keys: 1-3 teach the disks currently in view as that class, c clears all
samples, q quits.
"""
import cv2
import numpy as np

CAMERA_INDEX = 0
MIN_R, MAX_R = 20, 80          # disk radius limits in pixels
HOUGH_DP, HOUGH_MIN_DIST = 1.2, 40
HOUGH_PARAM1, HOUGH_PARAM2 = 100, 30
CENTRE_FRAC = 0.5              # sample only the inner half of the radius
L_WEIGHT, AB_WEIGHT = 0.5, 1.0  # lightness varies with glare more than hue
CLASS_NAMES = ["yellow", "purple", "blue"]


def detect_circles(bgr):
    gray = cv2.medianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), 5)
    circles = cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, dp=HOUGH_DP,
                               minDist=HOUGH_MIN_DIST, param1=HOUGH_PARAM1,
                               param2=HOUGH_PARAM2, minRadius=MIN_R, maxRadius=MAX_R)
    if circles is None:
        return []
    return [(int(x), int(y), int(r)) for x, y, r in np.round(circles[0]).astype(int)]


def centre_lab(bgr, x, y, r):
    """Mean Lab (L 0-100, a/b centred on 0) of the disk's centre region."""
    mask = np.zeros(bgr.shape[:2], np.uint8)
    cv2.circle(mask, (x, y), max(1, int(r * CENTRE_FRAC)), 255, -1)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    L, a, b = cv2.mean(lab, mask=mask)[:3]
    return np.array([L * 100 / 255, a - 128, b - 128])


def distance(p, q):
    d = p - q
    return float(np.sqrt(L_WEIGHT * d[0] ** 2 + AB_WEIGHT * (d[1] ** 2 + d[2] ** 2)))


def classify(lab, samples):
    """Return (label, distance) of the nearest taught sample, or (None, inf)."""
    best, best_d = None, float("inf")
    for sample_lab, label in samples:
        d = distance(lab, sample_lab)
        if d < best_d:
            best, best_d = label, d
    return best, best_d


def main():
    cap = cv2.VideoCapture(CAMERA_INDEX)
    samples = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        circles = detect_circles(frame)
        labs = [centre_lab(frame, x, y, r) for x, y, r in circles]
        for (x, y, r), lab in zip(circles, labs):
            label, d = classify(lab, samples)
            cv2.circle(frame, (x, y), r, (0, 255, 0), 2)
            cv2.putText(frame, f"{label or '?'} {d:.0f}", (x - r, y - r - 6),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
        cv2.imshow("disk sorter", frame)
        key = cv2.waitKey(1) & 0xFF
        if key == ord("q"):
            break
        if ord("1") <= key < ord("1") + len(CLASS_NAMES):
            name = CLASS_NAMES[key - ord("1")]
            samples += [(lab, name) for lab in labs]
            print(f"taught {len(labs)} sample(s) as {name}")
        elif key == ord("c"):
            samples.clear()
    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
