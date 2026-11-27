"""Live webcam loop: preview window, keyboard teaching and calibration overlay."""
import dataclasses
import time
from collections import Counter

import cv2
import numpy as np

from .camera import open_camera
from .classification import UNKNOWN, Classifier
from .config import Config
from .serial_out import SerialOut
from .sorter import Sorter

KEYS = """keys:
  1-9  teach every disk now in view as that class (hold disks still)
  t    cycle teach-on-crossing: every disk crossing the line is taught as the
       selected class instead of being sorted (for teaching on a moving belt)
  u    undo last teach        c  clear all samples
  k    toggle calibration overlay
  w    (calibration) toggle wide radius search, to find disks outside min_r/max_r
  p    print colour separation report
  q    quit"""

DRAW_BGR = {"yellow": (0, 220, 255), "purple": (200, 60, 160), "blue": (255, 120, 0),
            UNKNOWN: (0, 0, 255)}
FONT = cv2.FONT_HERSHEY_SIMPLEX


def _text(img, s, org, scale=0.5, colour=(255, 255, 255)):
    cv2.putText(img, s, org, FONT, scale, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(img, s, org, FONT, scale, colour, 1, cv2.LINE_AA)


def separation_lines(clf: Classifier):
    spread, gaps = clf.separation()
    lines = [f"spread {c}: {s:.1f}" for c, s in spread.items()]
    lines += [f"gap {a}-{b}: {g:.1f}" for (a, b), g in sorted(gaps.items(), key=lambda kv: kv[1])]
    lines.append(f"unknown threshold: {clf.unknown_threshold:.1f}"
                 "  (should be above every spread, below every gap)")
    return lines


def draw(frame, sorter: Sorter, calibrate, status):
    h, w = frame.shape[:2]
    tr = sorter.tracker
    pos = int(tr.line_pixels(frame.shape))
    if tr.axis == 1:
        cv2.line(frame, (0, pos), (w, pos), (0, 255, 255), 1)
    else:
        cv2.line(frame, (pos, 0), (pos, h), (0, 255, 255), 1)
    clf = sorter.classifier
    for x, y, r, lab in sorter.detections:
        label, d = clf.classify(lab)
        colour = DRAW_BGR.get(label, (255, 255, 255))
        cv2.circle(frame, (x, y), r, colour, 2)
        cv2.circle(frame, (x, y), max(1, int(r * sorter.cfg.detection.centre_frac)), colour, 1)
        _text(frame, f"{label} {d:.1f}" if d != float("inf") else "untaught", (x - r, y - r - 6))
        if calibrate:
            _text(frame, f"r={r} L{lab[0]:.0f} a{lab[1]:+.0f} b{lab[2]:+.0f}",
                  (x - r, y + r + 16), 0.45)
    if calibrate:
        for t in tr.tracks:
            s = tr.speed_mm_s(t)
            if s is not None:
                x, y = map(int, t.pos)
                _text(frame, f"#{t.id} {s:.0f} mm/s", (x - 30, y + 4), 0.45, (0, 255, 255))
    for i, line in enumerate(status):
        _text(frame, line, (8, 20 + 18 * i))


def calibration_status(sorter: Sorter, wide):
    radii = [r for _, _, r, _ in sorter.detections]
    d = sorter.cfg.detection
    lines = [f"radius limits {d.min_r}-{d.max_r} px" + ("  [WIDE SEARCH]" if wide else "")]
    if radii:
        r = float(np.median(radii))
        lines.append(f"median r {r:.1f} px = {2 * r / sorter.cfg.tracking.disk_diameter_mm:.2f} px/mm"
                     f"  suggest min_r={int(r * 0.8)} max_r={int(np.ceil(r * 1.2))}")
    else:
        lines.append("no disks found: press w for wide search, or lower param2")
    return lines + separation_lines(sorter.classifier)


def run(cfg: Config, calibrate=False, use_serial=True):
    ccfg = cfg.classification
    clf = Classifier(ccfg.classes, ccfg.l_weight, ccfg.ab_weight, ccfg.unknown_threshold)
    n = clf.load(ccfg.samples_file)
    print(f"loaded {n} sample(s) from {ccfg.samples_file}" if n else
          "no samples yet: teach each colour with the number keys")
    out = SerialOut(cfg.serial.port if use_serial else "", cfg.serial.baud, cfg.gates.heartbeat_s)
    sorter = Sorter(cfg, clf, out)
    cap = open_camera(cfg.camera)
    normal_det = cfg.detection
    wide = False
    teach_cycle = [None] + list(ccfg.classes)
    counts = Counter()
    last_t, fps = time.monotonic(), 0.0
    print(KEYS)

    def save():
        clf.save(ccfg.samples_file)

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                print("camera returned no frame; stopping")
                break
            t = time.monotonic()
            fps = 0.9 * fps + 0.1 / max(t - last_t, 1e-6)
            last_t = t
            for ev in sorter.process(frame, t):
                speed = f"{ev.speed_mm_s:.0f} mm/s" if ev.speed_mm_s else "speed ?"
                if ev.message is None:
                    save()
                    print(f"disk #{ev.track.id}: taught as {ev.label} ({speed})")
                else:
                    counts[ev.label] += 1
                    print(f"disk #{ev.track.id}: {ev.label} d={ev.distance:.1f} {speed}"
                          f" -> {ev.message.strip()}")
            for line in out.poll():
                print(f"board: {line}")

            status = [f"{fps:4.1f} fps  serial: {'on' if out.connected else 'off'}  samples: "
                      + " ".join(f"{c}={k}" for c, k in clf.counts().items()),
                      "sorted: " + " ".join(f"{c}={counts[c]}" for c in [*ccfg.classes, UNKNOWN])]
            if sorter.teach_label:
                status.append(f"TEACH ON CROSSING: {sorter.teach_label} (t to change)")
            if calibrate:
                status += calibration_status(sorter, wide)
            draw(frame, sorter, calibrate, status)
            cv2.imshow("disk sorter", frame)

            key = cv2.waitKey(1) & 0xFF
            if key == ord("q"):
                break
            if ord("1") <= key < ord("1") + len(ccfg.classes):
                label = ccfg.classes[key - ord("1")]
                n = clf.teach([lab for *_, lab in sorter.detections], label)
                save()
                print(f"taught {n} sample(s) as {label}")
            elif key == ord("t"):
                sorter.teach_label = teach_cycle[(teach_cycle.index(sorter.teach_label) + 1)
                                                 % len(teach_cycle)]
                print(f"teach on crossing: {sorter.teach_label or 'off'}")
            elif key == ord("u"):
                print(f"removed {clf.undo()} sample(s)")
                save()
            elif key == ord("c"):
                clf.clear()
                save()
                print("cleared all samples")
            elif key == ord("k"):
                calibrate = not calibrate
            elif key == ord("w") and calibrate:
                wide = not wide
                h, w = frame.shape[:2]
                cfg.detection = (dataclasses.replace(normal_det, min_r=5, max_r=min(h, w) // 4,
                                                     min_dist=10) if wide else normal_det)
                sorter.cfg = cfg
            elif key == ord("p"):
                print("\n".join(separation_lines(clf)))
    finally:
        cap.release()
        out.close()
        cv2.destroyAllWindows()
