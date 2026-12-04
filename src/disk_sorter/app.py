"""Live webcam loop: preview window, keyboard teaching and calibration overlay."""
import os
import queue
import sys
import threading
import time
from collections import Counter

import cv2
import numpy as np

from .camera import open_camera
from .classification import UNKNOWN, Classifier
from .config import Config, save_gate_position, write_servo_angles
from .serial_out import SerialOut
from .sorter import Sorter

KEYS = """keys:
  1-9  teach every disk now in view as that class (hold disks still)
  t    cycle teach-on-crossing: every disk crossing the line is taught as the
       selected class instead of being sorted (for teaching on a moving belt)
  u    undo last teach        c  clear all samples
  k    toggle calibration overlay
  r    reset learned belt scale/direction (e.g. after moving the camera)
  g N  set gate N to the one disk held in view (saved to the config file)
  p    print colour separation report
  q    quit"""

DRAW_BGR = {"yellow": (0, 220, 255), "purple": (200, 60, 160), "blue": (255, 120, 0),
            UNKNOWN: (0, 0, 255)}
ACROSS_MM = 60
FONT = cv2.FONT_HERSHEY_SIMPLEX


_OUTLINE = [(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]


def _text(img, s, org, scale=0.5, colour=(255, 255, 255)):
    # Dark outline from thin copies nudged 1 px each way. A single thick stroke would be
    # simpler, but in OpenCV 5 thickness also widens every glyph, so the shadow drifted
    # right of the text along the string (~14 px over a status line).
    x, y = org
    for dx, dy in _OUTLINE:
        cv2.putText(img, s, (x + dx, y + dy), FONT, scale, (0, 0, 0), 1, cv2.LINE_AA)
    cv2.putText(img, s, org, FONT, scale, colour, 1, cv2.LINE_AA)


def separation_lines(clf: Classifier):
    spread, gaps = clf.separation()
    lines = [f"spread {c}: {s:.1f}" for c, s in spread.items()]
    lines += [f"gap {a}-{b}: {g:.1f}" for (a, b), g in sorted(gaps.items(), key=lambda kv: kv[1])]
    lines.append(f"unknown threshold: {clf.unknown_threshold:.1f}"
                 "  (should be above every spread, below every gap)")
    return lines


def gate_text(mask: int) -> str:
    open_ = [str(g) for g in range(1, mask.bit_length() + 1) if mask >> (g - 1) & 1]
    return "gates: " + (" ".join(open_) if open_ else "closed")


def belt_text(sorter: Sorter) -> str:
    cal = sorter.calibration
    if not cal.locked:
        n, need = cal.progress
        return f"LEARNING {n}/{need}"
    text = (f"locked r={cal.radius_px:.0f}px {sorter.belt.px_per_mm:.2f} px/mm "
            f"dir {cal.angle_deg:.0f}\u00b0" if sorter.belt else f"locked r={cal.radius_px:.0f}px")
    # Recent disks disagree with the lock (a remount): nothing is routed until it follows.
    return text if sorter.settled else "RELEARNING (not sorting) " + text.removeprefix("locked ")


def status_lines(sorter: Sorter, fps, serial_on, counts):
    clf, classes = sorter.classifier, sorter.cfg.classification.classes
    lines = [f"{fps:4.1f} fps  serial: {'on' if serial_on else 'off'}  samples: "
             + " ".join(f"{c}={k}" for c, k in clf.counts().items()),
             f"{belt_text(sorter)}  {gate_text(sorter.mask)}",
             "sorted: " + " ".join(f"{c}={counts[c]}" for c in [*classes, UNKNOWN])]
    if sorter.teach_label:
        lines.append(f"TEACH ON CROSSING: {sorter.teach_label} (t to change)")
    if sorter.view_busy:
        lines.append("VIEW BLOCKED OR TOO BUSY: not looking for disks")
    lines += sorter.view_warnings
    return lines


def suggest_text(sorter: Sorter):
    r = sorter.calibration.radius_px
    if r is None:
        return "suggest min_r/max_r: waiting for the belt to lock"
    return f"suggest min_r={int(r * 0.8)} max_r={int(np.ceil(r * 1.2))}"


def calibration_status(sorter: Sorter):
    return [suggest_text(sorter)] + separation_lines(sorter.classifier)


def _line(img, belt, s_mm, colour, thick):
    a = tuple(int(v) for v in belt.point(s_mm, -ACROSS_MM))
    b = tuple(int(v) for v in belt.point(s_mm, ACROSS_MM))
    cv2.line(img, a, b, colour, thick)


def draw_belt(frame, sorter: Sorter):
    belt = sorter.belt
    if belt is None:
        return
    c = tuple(int(v) for v in belt.centre)
    cv2.arrowedLine(frame, c, tuple(int(v) for v in belt.point(60)), (255, 255, 0), 2,
                    tipLength=0.2)
    _line(frame, belt, sorter.cfg.tracking.classify_mm, (0, 255, 255), 1)
    for g, pos in enumerate(sorter.cfg.gates.positions_mm, 1):
        is_open = sorter.mask >> (g - 1) & 1
        _line(frame, belt, pos, (0, 255, 0) if is_open else (160, 160, 160),
              4 if is_open else 1)


def label_text(sorter: Sorter, tr) -> tuple[str | None, str]:
    """(label, text) for a tracked disk: its fixed label once classified (the one that
    routes it), otherwise a live classification of this frame's colour."""
    if tr.label is not None:
        return tr.label, tr.label
    if not sorter.in_band(tr):
        return None, f"ignored r={tr.radii[-1]:.0f}"
    label, d = sorter.classifier.classify(tr.labs[-1])
    return label, label if d == float("inf") else f"{label} {d:.1f}"


def speed_text(tr, belt) -> str:
    """'#id v=NN mm/s': speed along the belt over the speed window."""
    v = tr.velocity()
    if v is None:
        return f"#{tr.id} v=-- mm/s"
    return f"#{tr.id} v={float(np.dot(v, belt.u)) / belt.px_per_mm:.0f} mm/s"


def draw_disks(frame, sorter: Sorter, calibrate):
    belt = sorter.belt
    for tr in sorter.seen:
        x, y = (int(v) for v in tr.pos)
        r, lab = int(tr.radii[-1]), tr.labs[-1]
        label, text = label_text(sorter, tr)
        colour = DRAW_BGR.get(label, (255, 255, 255) if label else (128, 128, 128))
        cv2.circle(frame, (x, y), r, colour, 2)
        if belt is not None:
            text += f" s={belt.s_mm(x, y):.0f} mm"
            _text(frame, speed_text(tr, belt), (x - r, y - r - 24))
        _text(frame, text, (x - r, y - r - 6))
        if calibrate:
            _text(frame, f"r={r} L{lab[0]:.0f} a{lab[1]:+.0f} b{lab[2]:+.0f}",
                  (x - r, y + r + 16), 0.45)


def draw(frame, sorter: Sorter, calibrate, status):
    draw_belt(frame, sorter)
    draw_disks(frame, sorter, calibrate)
    for i, line in enumerate(status):
        _text(frame, line, (8, 20 + 18 * i))


def pending_gate_text(sorter: Sorter, state: dict) -> str | None:
    if not state.get("pending_gate"):
        return None
    return f"SET GATE: press 1-{len(sorter.cfg.gates.positions_mm)}"


def set_gate(sorter: Sorter, gate: int, config_path: str) -> str:
    """Move gate `gate` to the one in-band disk now in view and save it to config_path.
    Returns the message to print; refusals change nothing."""
    if not sorter.calibration.locked or sorter.belt is None:
        return "set gate: belt not locked yet"
    if not sorter.settled:
        return "set gate: belt not settled (camera moved? wait for it to relearn)"
    disks = [d for d in sorter.detections if sorter.in_band_radius(d[2])]
    if len(disks) != 1:
        return f"set gate: need exactly one disk in view (found {len(disks)})"
    x, y, *_ = disks[0]
    s = round(sorter.belt.s_mm(x, y) * 2) / 2
    return save_gate_position(sorter.cfg, gate, s, config_path)


def gate_command(line: str, sorter: Sorter, state: dict) -> str:
    """"gate <n> <mm> [<in_s> <out_s>]": put gate n at mm, and set its arm times if
    given (typed in the launcher), and save it, with the same checks as set-gate."""
    parts = line.split()
    try:
        if len(parts) not in (3, 5):
            raise ValueError
        gate, mm = int(parts[1]), float(parts[2])
        in_s, out_s = (float(parts[3]), float(parts[4])) if len(parts) == 5 else (None, None)
    except ValueError:
        return f"set gate: expected 'gate <number> <mm> [<in s> <out s>]', got {line!r}"
    return save_gate_position(sorter.cfg, gate, mm, state.get("config_path", "config.toml"),
                              in_s, out_s)


def handle_command(ch: str, sorter: Sorter, state: dict, save) -> bool:
    """Act on one key (from the video window or a stdin line). Returns True to quit.
    state holds "calibrate" (overlay on/off), "pending_gate" (after g) and
    "config_path" (where set-gate saves)."""
    if state.get("pending_gate"):
        state["pending_gate"] = False
        n = len(sorter.cfg.gates.positions_mm)
        if "1" <= ch <= "9" and int(ch) <= n:
            print(set_gate(sorter, int(ch), state.get("config_path", "config.toml")))
        elif ch:
            print("set gate: cancelled")
        return False
    if ch == "g":
        state["pending_gate"] = True
        print(pending_gate_text(sorter, state))
        return False
    clf = sorter.classifier
    classes = sorter.cfg.classification.classes
    if ch == "q":
        return True
    if "1" <= ch <= "9" and int(ch) <= len(classes):
        label = classes[int(ch) - 1]
        n = clf.teach([lab for *_, r, lab in sorter.detections
                       if sorter.in_band_radius(r)], label)
        save()
        print(f"taught {n} sample(s) as {label}")
    elif ch == "t":
        cycle = [None] + list(classes)
        sorter.teach_label = cycle[(cycle.index(sorter.teach_label) + 1) % len(cycle)]
        print(f"teach on crossing: {sorter.teach_label or 'off'}")
    elif ch == "u":
        print(f"removed {clf.undo()} sample(s)")
        save()
    elif ch == "c":
        clf.clear()
        save()
        print("cleared all samples")
    elif ch == "k":
        state["calibrate"] = not state["calibrate"]
    elif ch == "r":
        sorter.reset_learning()
        print("learning reset")
    elif ch == "p":
        print("\n".join(separation_lines(clf)))
    return False


def servo_command(line: str, sorter: Sorter, state: dict) -> str:
    """Act on a launcher servo line; returns the message to print.
    "servo <gate> <rest> <divert> [rest|divert]" sets that gate's angles (here and on
    the board) and, if a position is named, holds it there for a few seconds; "servo save" writes every
    gate's angles to config_path. Bad lines change nothing."""
    g = sorter.cfg.gates
    parts = line.split()
    if parts == ["servo", "save"]:
        path = state.get("config_path", "config.toml")
        try:
            write_servo_angles(path, g.rest_deg, g.divert_deg)
        except (OSError, ValueError) as e:
            return f"servo: could not save ({e})"
        return f"servo angles saved to {path}: rest {g.rest_deg}, divert {g.divert_deg}"
    n = len(g.positions_mm)
    try:
        _, gate, rest, divert, *pose = parts
        gate, rest, divert = int(gate), int(rest), int(divert)
    except ValueError:
        return f"servo: expected 'servo <gate> <rest> <divert> [rest|divert]', got {line!r}"
    if not 1 <= gate <= n or not (0 <= rest <= 180 and 0 <= divert <= 180) \
            or pose not in ([], ["rest"], ["divert"]):
        return f"servo: need gate 1-{n}, angles 0-180 and rest or divert, got {line!r}"
    g.rest_deg[gate - 1], g.divert_deg[gate - 1] = rest, divert
    sorter.out.set_angles(gate, rest, divert)
    board = "" if sorter.out.connected else " (no board connected)"
    if not pose:
        return f"servo: gate {gate} rest {rest}, divert {divert}{board}"
    sorter.out.pose(gate, divert=pose == ["divert"])
    return f"servo: gate {gate} rest {rest}, divert {divert}; showing {pose[0]}{board}"


def split_commands(lines: list[str]) -> tuple[list[str], str]:
    """Separate whole-line commands (servo ..., gate ...) from single-key ones, which are
    joined into one string of keys. A servo line read key by key would teach, reset
    learning and more."""
    whole = [l for l in lines if l.split()[0] in WHOLE_LINE]
    keys = "".join(l for l in lines if l.split()[0] not in WHOLE_LINE)
    return whole, keys


WHOLE_LINE = {"servo": servo_command, "gate": gate_command}


def detach_output():
    """Send further prints to /dev/null. Used when the launcher that reads our output
    has gone (stdin hit EOF): printing into its closed pipe would raise BrokenPipeError
    and stop the sorter mid-run."""
    devnull = open(os.devnull, "w")
    sys.stdout = sys.stderr = devnull


def start_stdin_reader(stream=None, on_eof=None) -> queue.Queue:
    """Read command lines from stream (default stdin) on a daemon thread. Each stripped,
    non-empty line goes on the returned queue; at EOF the thread calls on_eof (if given)
    and ends quietly."""
    stream = sys.stdin if stream is None else stream
    q: queue.Queue = queue.Queue()

    def read():
        try:
            for line in stream:
                line = line.strip()
                if line:
                    q.put(line)
        except (OSError, ValueError):
            pass
        if on_eof is not None:
            on_eof()

    threading.Thread(target=read, daemon=True, name="stdin-commands").start()
    return q


STALL_S = 0.5       # a frame slower than this is reported with the step that took longest


def stall_text(marks: list[tuple[str, float]], sorter: Sorter) -> str | None:
    """One line saying where a slow frame's time went, or None if it was quick enough.
    marks = [("start", t0), (step, time that step ended), ...]."""
    total = marks[-1][1] - marks[0][1]
    if total < STALL_S:
        return None
    steps = {name: t - prev for (_, prev), (name, t) in zip(marks, marks[1:])}
    detail = ", ".join(f"{name} {s:.2f}" for name, s in steps.items())
    return (f"stall at {time.strftime('%H:%M:%S')}: frame took {total:.2f} s, mostly "
            f"{max(steps, key=steps.get)} ({detail}; {len(sorter.detections)} circles, "
            f"{len(sorter.tracker.tracks)} tracks)")


def run(cfg: Config, calibrate=False, use_serial=True, stdin_commands=False,
        config_path="config.toml"):
    ccfg = cfg.classification
    clf = Classifier(ccfg.classes, ccfg.l_weight, ccfg.ab_weight, ccfg.unknown_threshold)
    n = clf.load(ccfg.samples_file)
    print(f"loaded {n} sample(s) from {ccfg.samples_file}" if n else
          "no samples yet: teach each colour with the number keys")
    out = SerialOut(cfg.serial.port if use_serial else "", cfg.serial.baud, cfg.gates.heartbeat_s,
                    cfg.gates.rest_deg, cfg.gates.divert_deg)
    sorter = Sorter(cfg, clf, out)
    cap = open_camera(cfg.camera)
    seen_conflicts: list[int] = []
    shown_warnings: list[str] = []
    state = {"calibrate": calibrate, "pending_gate": False, "config_path": config_path}
    commands = start_stdin_reader(on_eof=detach_output) if stdin_commands else None
    counts = Counter()
    last_t, fps = time.monotonic(), 0.0
    first = True         # opening the camera makes the first frame slow: not a stall
    clock = time.perf_counter
    print(KEYS)

    def save():
        clf.save(ccfg.samples_file)

    try:
        while True:
            marks = [("start", clock())]
            ok, frame = cap.read()
            marks.append(("camera", clock()))
            if not ok:
                print("camera returned no frame; stopping")
                break
            t = time.monotonic()
            fps = 0.9 * fps + 0.1 / max(t - last_t, 1e-6)
            last_t = t
            events = sorter.process(frame, t)
            marks.append(("detect", clock()))
            for ev in events:
                if ev.taught:
                    save()
                    print(f"disk #{ev.track.id}: taught as {ev.label}")
                else:
                    counts[ev.label] += 1
                    dest = f"gate {ev.gate}" if ev.gate else "end bin"
                    print(f"disk #{ev.track.id}: {ev.label} d={ev.distance:.1f} -> {dest}")
            for g in sorter.conflicts:
                if g not in seen_conflicts:
                    print(f"conflict at gate {g}")
            seen_conflicts = list(sorter.conflicts)
            if sorter.view_warnings != shown_warnings:
                for w in sorter.view_warnings:
                    print(w)
                shown_warnings = list(sorter.view_warnings)
            for line in out.poll():
                print(f"board: {line}")
            marks.append(("output", clock()))

            status = status_lines(sorter, fps, out.connected, counts)
            if pending_gate_text(sorter, state):
                status.append(pending_gate_text(sorter, state))
            if state["calibrate"]:
                status += calibration_status(sorter)
            draw(frame, sorter, state["calibrate"], status)
            cv2.imshow("disk sorter", frame)
            marks.append(("display", clock()))

            key = cv2.waitKey(1) & 0xFF
            marks.append(("window", clock()))
            lines = []
            while commands is not None and not commands.empty():
                lines.append(commands.get_nowait())
            whole, typed = split_commands(lines)
            for line in whole:
                print(WHOLE_LINE[line.split()[0]](line, sorter, state))
            keys = (chr(key) if key != 0xFF else "") + typed
            if any(handle_command(ch, sorter, state, save) for ch in keys):
                break
            marks.append(("commands", clock()))
            stall = None if first else stall_text(marks, sorter)
            first = False
            if stall:
                print(stall)
    finally:
        cap.release()
        out.close()
        cv2.destroyAllWindows()
