"""Synthetic belts through the whole pipeline: learn, classify at the line, open gates."""
import math

import numpy as np
import pytest

from conftest import FPS, belt_axis, belt_frames, belt_layout, belt_travel, make_frame
from disk_sorter.classification import Classifier
from disk_sorter.config import Config
from disk_sorter.detection import detect
from disk_sorter.calibration import BeltFrame
from disk_sorter.sorter import Sorter, view_warnings

CLASSES = ["yellow", "purple", "blue"]
ROUTES = {"yellow": 1, "purple": 2}
D_MM = 24.65
# The default gates (40, 90 mm) fall outside a 640x480 frame for some of these radii and
# angles; these keep both gates, and a disk just past gate 2, in view for all of them.
GATES = [10.0, 35.0]
WINDOW = (-25.0, 20.0)       # a gate may be open only while its disk is this close, mm
SPEED_MM_S = 20.0            # fast enough to be quick, slow enough that lead stays in WINDOW


def ppm(r):
    return 2 * r / D_MM


def ppf(r, mm_s=SPEED_MM_S):
    return mm_s * ppm(r) / FPS


class FakeOut:
    def __init__(self):
        self.sent = []

    def set_gates(self, mask, t):
        self.sent.append((t, mask))
        return f"G{mask}\n"


@pytest.fixture(scope="module")
def taught():
    clf = Classifier(CLASSES, unknown_threshold=20)
    for c in CLASSES:
        (*_, lab), = detect(make_frame([(320, 240, c)]), Config().detection)
        clf.teach([lab], c)
    return clf


def make_sorter(clf, gates=GATES):
    cfg = Config()
    cfg.gates.positions_mm = list(gates)
    fresh = Classifier(CLASSES, unknown_threshold=20)
    for lab, label in zip(clf.labs, clf.labels):
        fresh.teach([lab], label)
    return Sorter(cfg, fresh, FakeOut())


def lineup(colours, r, first_mm=0.0, spacing_mm=45.0, across_px=0.0):
    """Disks entering one after another: (offset_along_px, offset_across_px, colour)."""
    return [(-r - (first_mm + k * spacing_mm) * ppm(r), across_px, c)
            for k, c in enumerate(colours)]


def frames_until(disks, angle, r, speed, s_end_mm, stops=()):
    """Frames needed for the last disk to reach s_end_mm (plus any stopped frames)."""
    _, _, _, entry = belt_axis(angle)
    lag = max(entry - along for along, _, _ in disks) + s_end_mm * ppm(r)
    return int(math.ceil(lag / speed)) + sum(b - a for a, b in stops) + 1


def run(sorter, disks, angle, r, speed, frames, stops=(), t0=0.0):
    """Returns [(mask, [true s_mm per disk], events)] per frame."""
    log = []
    for i, (frame, t) in enumerate(belt_frames(disks, angle, r, speed, frames, stops=stops)):
        events = sorter.process(frame, t0 + t)
        truth = [s / ppm(r) for *_, s in
                 belt_layout(disks, angle, belt_travel(i, speed, stops))]
        log.append((sorter.mask, truth, events))
    return log


def events_of(log):
    return [e for *_, evs in log for e in evs]


def check_routing(log, disks, routed, gates=GATES):
    """Every opening of gate g belongs to a routed disk for g that is at g; every such
    disk opens its gate at least once."""
    colours = [c for *_, c in disks]
    opened = set()
    for k, (mask, truth, _) in enumerate(log):
        for g, p in enumerate(gates, 1):
            if not mask & (1 << (g - 1)):
                continue
            here = [i for i in routed if ROUTES.get(colours[i]) == g
                    and p + WINDOW[0] <= truth[i] <= p + WINDOW[1]]
            assert here, (f"frame {k}: gate {g} open, s = "
                          f"{[(colours[i], round(truth[i], 1)) for i in range(len(disks))]}")
            opened.update(here)
    assert opened == {i for i in routed if colours[i] in ROUTES}
    labels = sorted(e.label for e in events_of(log))
    assert labels == sorted(colours[i] for i in routed)
    for e in events_of(log):
        assert e.gate == ROUTES.get(e.label) and not e.taught


LEARNERS = ["yellow", "purple", "yellow"]
ROUTED = ["yellow", "purple", "blue", "purple", "blue", "yellow"]


def learners_then(colours, r, gap_mm=70.0, spacing_mm=45.0):
    """Three learning disks, then colours spaced so they enter after lock."""
    first = lineup(LEARNERS, r, spacing_mm=spacing_mm)
    start = 2 * spacing_mm + gap_mm
    return first + lineup(colours, r, first_mm=start, spacing_mm=spacing_mm)


def test_first_three_disks_open_nothing(taught):
    sorter = make_sorter(taught)
    r, angle, speed = 40, 90, ppf(40)
    disks = lineup(LEARNERS, r)
    log = run(sorter, disks, angle, r, speed,
              frames_until(disks, angle, r, speed, GATES[-1] + 25))
    assert sorter.calibration.locked
    assert all(mask == 0 for mask, *_ in log)
    assert all(m == 0 for _, m in sorter.out.sent)
    assert events_of(log) == []


@pytest.mark.parametrize("angle,r", [(0, 40), (30, 40), (90, 25), (225, 60)])
def test_each_disk_opens_its_gate_only_at_the_gate(taught, angle, r):
    sorter = make_sorter(taught)
    disks = learners_then(ROUTED, r)
    speed = ppf(r)
    log = run(sorter, disks, angle, r, speed,
              frames_until(disks, angle, r, speed, GATES[-1] + 25))
    # Each direction sample is one diameter of travel, so a few px of centre error
    # is a few degrees.
    assert (sorter.calibration.angle_deg - angle + 180) % 360 - 180 == pytest.approx(0, abs=5)
    assert sorter.calibration.radius_px == pytest.approx(r, abs=2)
    check_routing(log, disks, routed=range(len(LEARNERS), len(disks)))


def test_slow_belt(taught):
    sorter = make_sorter(taught)
    r, angle, speed = 40, 90, 0.5
    disks = learners_then(["yellow", "purple", "blue"], r, spacing_mm=40.0, gap_mm=40.0)
    log = run(sorter, disks, angle, r, speed,
              frames_until(disks, angle, r, speed, GATES[-1] + 25))
    check_routing(log, disks, routed=range(len(LEARNERS), len(disks)))


def test_stop_before_gate(taught):
    gates = [40.0, 65.0]
    sorter = make_sorter(taught, gates)
    r, angle, speed = 40, 0, ppf(40)
    disks = learners_then(["yellow"], r)
    _, _, _, entry = belt_axis(angle)
    # Stop when the yellow disk is at s = 10 mm, for 3 s.
    start = int(round((entry + 10 * ppm(r) - disks[-1][0]) / speed))
    stops = [(start, start + 3 * FPS)]
    log = run(sorter, disks, angle, r, speed,
              frames_until(disks, angle, r, speed, gates[-1] + 25, stops), stops=stops)
    during = log[start:start + 3 * FPS]
    assert during[0][1][-1] == pytest.approx(10, abs=0.5)
    assert all(mask & 1 == 0 for mask, *_ in during)
    after = [mask & 1 for mask, *_ in log[start + 3 * FPS:]]
    assert any(after)
    check_routing(log, disks, routed=[len(disks) - 1], gates=gates)


def test_disk_first_seen_past_classify_line_is_ignored(taught):
    sorter = make_sorter(taught)
    r, angle, speed = 40, 90, ppf(40)
    disks = lineup(LEARNERS, r)
    log = run(sorter, disks, angle, r, speed,
              frames_until(disks, angle, r, speed, 120))      # all gone from view
    assert sorter.calibration.locked
    _, _, _, entry = belt_axis(angle)
    late = [(entry, 0.0, "yellow")]                            # appears at s = 0
    log2 = run(sorter, late, angle, r, speed, 3 * FPS, t0=len(log) / FPS)
    assert log2[0][1][0] == pytest.approx(0)
    assert events_of(log2) == []
    assert all(mask == 0 for mask, *_ in log2)


def test_long_frame_gap_closes_gates(taught):
    sorter = make_sorter(taught)
    r, angle, speed = 40, 90, ppf(40)
    disks = learners_then(["yellow"], r)
    t = 0.0
    for i, (frame, t) in enumerate(belt_frames(disks, angle, r, speed, 2000)):
        sorter.process(frame, t)
        if sorter.mask & 1:
            break
    assert sorter.mask & 1
    blank = np.full((480, 640, 3), 128, np.uint8)
    sorter.process(blank, t + 2.0)
    assert sorter.mask == 0
    assert sorter.out.sent[-1] == (t + 2.0, 0)


def test_downstream_motion_not_learned(taught):
    sorter = make_sorter(taught)
    r, angle, speed = 40, 90, ppf(40)
    disks = lineup(LEARNERS, r)
    log = run(sorter, disks, angle, r, speed,
              frames_until(disks, angle, r, speed, 120))
    learned = sorter.calibration.angle_deg
    assert learned == pytest.approx(90, abs=5)
    # Disks crossing sideways (0 deg), past the last gate (s = 45 mm on the 90 deg belt).
    sideways = lineup(["blue"] * 4, r, spacing_mm=45.0, across_px=45 * ppm(r))
    run(sorter, sideways, 0, r, speed, frames_until(sideways, 0, r, speed, 110),
        t0=len(log) / FPS)
    assert sorter.calibration.angle_deg == pytest.approx(learned, abs=2)
    assert sorter.calibration.radius_px == pytest.approx(r, abs=2)


def test_teach_on_crossing(taught):
    sorter = make_sorter(taught)
    sorter.teach_label = "blue"
    before = sorter.classifier.counts()["blue"]
    r, angle, speed = 40, 90, ppf(40)
    disks = learners_then(["blue"], r)
    log = run(sorter, disks, angle, r, speed,
              frames_until(disks, angle, r, speed, GATES[-1] + 25))
    assert sorter.classifier.counts()["blue"] == before + 1
    (ev,) = events_of(log)
    assert ev.taught and ev.gate is None and ev.track.label is None
    assert all(mask == 0 for mask, *_ in log)


def test_new_track_after_expiry_is_seen_locked(taught, cfg):
    # CPython reuses a freed Track's address for the next one, so "is this track new?"
    # must not be keyed on id(track).
    sorter = Sorter(cfg, taught, FakeOut())
    assert sorter.calibration.locked              # radius and direction are pinned
    for k in range(20):
        t = 10.0 * k
        sorter.process(make_frame([(320, 100, "yellow")]), t)
        # The first track expires on the same frame that a new disk appears.
        sorter.process(make_frame([(200, 300, "purple")]), t + 2 * cfg.tracking.max_missed_s)
        (tr,) = sorter.tracker.tracks
        assert tr.seen_locked, f"round {k}: new track #{tr.id} not marked seen_locked"
        sorter.reset_learning()


def test_remount_to_a_new_height_relearns_the_scale(taught):
    # Lock at r = 30 px, then the camera is lowered: disks now look 50% bigger, outside
    # the learned radius band. Learning must follow them, and they must sort again.
    sorter = make_sorter(taught)
    r, angle = 30, 90
    disks = lineup(["blue"] * 5, r)
    log = run(sorter, disks, angle, r, ppf(r), frames_until(disks, angle, r, ppf(r), 120))
    assert sorter.calibration.radius_px == pytest.approx(r, abs=2)
    t0 = len(log) / FPS
    r2 = 45
    relearn = lineup(["blue"] * 8, r2)
    log = run(sorter, relearn, angle, r2, ppf(r2, 40.0),
              frames_until(relearn, angle, r2, ppf(r2, 40.0), 120), t0=t0)
    assert sorter.calibration.radius_px == pytest.approx(r2, abs=2)
    assert sorter.calibration.angle_deg == pytest.approx(angle, abs=5)
    t0 += len(log) / FPS
    disks = lineup(["yellow", "purple", "blue", "yellow"], r2)
    log = run(sorter, disks, angle, r2, ppf(r2),
              frames_until(disks, angle, r2, ppf(r2), GATES[-1] + 25), t0=t0)
    check_routing(log, disks, routed=range(len(disks)))


def test_fast_belt_opens_gate_with_speed_lead(taught):
    # At 150 mm/s the speed lead (v * in_s) dwarfs margin_mm: each gate
    # must first open when the disk's leading edge is that far away, not at the margin.
    gates = [60.0, 100.0]
    sorter = make_sorter(taught, gates)
    gc = sorter.cfg.gates
    r, angle, mm_s = 25, 0, 150.0
    speed = ppf(r, mm_s)
    disks = learners_then(["yellow", "purple"], r, spacing_mm=100.0)
    log = run(sorter, disks, angle, r, speed,
              frames_until(disks, angle, r, speed, gates[-1] + 25))
    r_mm, step_mm = D_MM / 2, mm_s / FPS
    expected = mm_s * gc.in_s[0] + gc.margin_mm
    assert expected - gc.margin_mm > 5 * step_mm        # the lead is what's under test
    for g, (p, i) in enumerate(zip(gates, (len(LEARNERS), len(LEARNERS) + 1)), 1):
        first = next(k for k, (mask, *_) in enumerate(log) if mask & (1 << (g - 1)))
        gap = p - (log[first][1][i] + r_mm)
        assert gap == pytest.approx(expected, abs=step_mm + 1), f"gate {g}"
    assert [(e.label, e.gate) for e in events_of(log)] == [("yellow", 1), ("purple", 2)]


def test_speed_lead_recovers_quickly_after_a_restart(taught, monkeypatch):
    # After a stop the 1 s speed window still holds stopped samples; the lead must not
    # wait for them to age out, or a restarting disk reaches its gate before it opens.
    import disk_sorter.sorter as sorter_mod
    fed = {}                          # frame time -> DiskStates given to gate_mask
    real = sorter_mod.gate_mask
    monkeypatch.setattr(sorter_mod, "gate_mask",
                        lambda disks, gc: (fed.__setitem__(now[0], list(disks)),
                                           real(disks, gc))[1])
    now = [0.0]
    gates = [40.0, 65.0]
    sorter = make_sorter(taught, gates)
    r, angle, mm_s = 40, 0, 60.0
    speed = ppf(r, mm_s)
    disks = learners_then(["yellow"], r)
    _, _, _, entry = belt_axis(angle)
    start = int(round((entry - 10 * ppm(r) - disks[-1][0]) / speed))   # stop at s = -10
    stops = [(start, start + 2 * FPS)]
    for i, (frame, t) in enumerate(belt_frames(disks, angle, r, speed,
                                                start + 2 * FPS + 12, stops=stops)):
        now[0] = t
        sorter.process(frame, t)
    s_stop = belt_layout(disks, angle, belt_travel(start, speed, stops))[-1][3] / ppm(r)
    assert s_stop == pytest.approx(-10, abs=mm_s / FPS)
    moving = start + 2 * FPS          # the belt moves again from the next frame on
    (stopped,) = [d for d in fed[(moving - 1) / FPS] if d.gate == 1]
    assert abs(stopped.v_mm_s) < 2
    k = int(0.35 * FPS)
    (restarted,) = [d for d in fed[(moving + k) / FPS] if d.gate == 1]
    assert restarted.v_mm_s >= 0.8 * mm_s


def test_view_warnings_flag_gates_and_line_outside_the_frame():
    cfg = Config()
    tc, gc = cfg.tracking, cfg.gates
    belt = BeltFrame((320.0, 240.0), (1.0, 0.0), 4.0)    # 80 mm from centre to edge
    gc.positions_mm = [40.0, 62.0]
    assert view_warnings(belt, (480, 640), tc, gc) == []
    gc.positions_mm = [40.0, 90.0]                        # max = 80 - 12.3 - 5 = 62.7 mm
    assert view_warnings(belt, (480, 640), tc, gc) == [
        "warning: gate 2 at 90 mm is outside the view (max 63 mm)"]
    tc.classify_mm = -70.0                                # min = -(80 - 12.3) = -67.7 mm
    assert view_warnings(belt, (480, 640), tc, gc)[-1] == (
        "warning: classify line at -70 mm is outside the view (min -68 mm)")
    # Diagonal travel: the axis leaves through the bottom edge, 300 px = 75 mm away.
    diag = BeltFrame((320.0, 240.0), (0.6, 0.8), 4.0)
    tc.classify_mm, gc.positions_mm = -30.0, [40.0, 60.0]
    assert view_warnings(diag, (480, 640), tc, gc) == [
        "warning: gate 2 at 60 mm is outside the view (max 58 mm)"]


def test_view_warnings_flag_a_classify_line_outside_the_searched_region():
    cfg = Config()
    tc, gc = cfg.tracking, cfg.gates
    gc.positions_mm = [40.0, 62.0]
    up = BeltFrame((640.0, 360.0), (0.0, -1.0), 2.5)       # rig: travel up, line at y 435
    shape = (720, 1280)
    assert view_warnings(up, shape, tc, gc, region=[315, 340, 985, 720]) == []
    assert view_warnings(up, shape, tc, gc, region=[315, 480, 985, 720]) == [
        "warning: classify line at -30 mm is not inside [detection] region with a disk "
        "diameter to spare on each side: disks are not classified"]


def test_sorter_reports_view_warnings_once_locked(taught, cfg):
    sorter = Sorter(cfg, taught, FakeOut())               # pinned: locked from the start
    assert sorter.view_warnings == []
    sorter.process(make_frame([]), 0.0)                   # 240 px / 3.245 px/mm = 74 mm
    assert sorter.view_warnings == ["warning: gate 2 at 90 mm is outside the view (max 57 mm)"]
    sorter.reset_learning()
    assert sorter.view_warnings == []


def test_classification_uses_the_tracks_mean_lab(taught, monkeypatch):
    from disk_sorter.tracking import Track
    sorter = make_sorter(taught)
    purple = taught.labs[taught.labels.index("purple")]
    yellow = taught.labs[taught.labels.index("yellow")]
    tr = Track(1)
    tr.labs.extend([yellow, yellow])
    monkeypatch.setattr(Track, "mean_lab", property(lambda self: purple))
    ev = sorter._classify(tr)
    assert (ev.label, ev.gate, tr.label) == ("purple", 2, "purple")


@pytest.mark.parametrize("n_old", [4, 5])
def test_no_routing_while_relearning_after_a_remount(taught, n_old):
    # Lock at r = 30 px (an even window too, whose median goes halfway), then lower the
    # camera. Until the learned radius is a new-size disk, no gate may open and no disk
    # may be routed: positions in mm are wrong at the old or a halfway scale.
    sorter = make_sorter(taught)
    r, angle = 30, 90
    disks = lineup(["blue"] * n_old, r)
    log = run(sorter, disks, angle, r, ppf(r), frames_until(disks, angle, r, ppf(r), 120))
    t0 = len(log) / FPS
    r2 = 45
    new = lineup(["yellow"] * 12, r2)
    events_seen = []
    for i, (frame, t) in enumerate(belt_frames(new, angle, r2, ppf(r2),
                                               frames_until(new, angle, r2, ppf(r2), 60))):
        events = sorter.process(frame, t0 + t)
        events_seen += events
        rp = sorter.calibration.radius_px
        right = rp is not None and abs(rp - r2) <= 2      # the phantom median is ~38
        assert sorter.mask == 0 or right, f"frame {i}: gate open at radius_px={rp}"
        for e in events:
            assert e.gate is None or right, f"frame {i}: routed at radius_px={rp}"
    assert sorter.calibration.settled
    assert sorter.calibration.radius_px == pytest.approx(r2, abs=2)
    assert any(e.gate == 1 for e in events_seen), "sorting never resumed"


def test_hands_and_untaught_things_do_not_teach_the_belt(taught):
    """Once colours are taught, only disks of a taught colour feed belt learning: on the
    rig, fingers moving across the view were read as disks going the wrong way and
    unsettled the belt (nothing sorted until it relearned)."""
    sorter = make_sorter(taught)
    r, angle = 40, 90
    disks = lineup(LEARNERS, r)
    log = run(sorter, disks, angle, r, ppf(r), frames_until(disks, angle, r, ppf(r), 60))
    assert sorter.calibration.locked and sorter.settled
    t0 = len(log) / FPS
    for k in range(60):                  # two green things drift across, upstream
        frame = make_frame([(100 + 5 * k, 60, "green"), (560 - 5 * k, 150, "green")], r=r,
                           seed=k)
        sorter.process(frame, t0 + k / FPS)
    assert sorter.settled
    assert sorter.calibration.angle_deg == pytest.approx(angle, abs=5)


def test_before_teaching_any_disk_teaches_the_belt():
    sorter = Sorter(Config(), Classifier(CLASSES, unknown_threshold=20), FakeOut())
    r, angle = 40, 90
    disks = lineup(["green"] * 3, r)
    run(sorter, disks, angle, r, ppf(r), frames_until(disks, angle, r, ppf(r), 60))
    assert sorter.calibration.locked


def test_fast_disks_missed_near_the_line_are_still_classified(taught):
    """At speed, motion blur makes detection drop out for several frames. A disk lost
    just before the classify line must be picked up again as the same disk (so it is
    classified) by predicting it at the belt's speed."""
    sorter = make_sorter(taught)
    r, angle = 40, 90
    speed = ppf(r, 200.0)                 # ~22 px a frame
    colours = ["yellow", "purple", "blue", "yellow", "blue", "purple"]
    disks = learners_then(colours, r, gap_mm=60.0, spacing_mm=60.0)
    labels = []
    for i in range(frames_until(disks, angle, r, speed, 60)):
        layout = belt_layout(disks, angle, belt_travel(i, speed))
        shown = [(x, y, c) for k, (x, y, c, s) in enumerate(layout)
                 if -r < x < 640 + r and -r < y < 480 + r
                 and not (k >= len(LEARNERS) and -50 <= s / ppm(r) <= -5)]
        frame = make_frame(shown, r=r, seed=i % 8)   # each routed disk hidden ~7 frames
        labels += [e.label for e in sorter.process(frame, i / FPS)]
    assert labels == colours


def lock_then(sorter, r=40, angle=90):
    disks = lineup(LEARNERS, r)
    log = run(sorter, disks, angle, r, ppf(r), frames_until(disks, angle, r, ppf(r), 60))
    assert sorter.calibration.locked and sorter.settled
    return len(log) / FPS


def test_disks_pushed_backwards_do_not_relearn_the_belt(taught):
    """On the rig a column of disks was pushed backwards (a jam or the belt reversed):
    they outvoted the learned direction and nothing sorted for 30 s."""
    sorter = make_sorter(taught)
    t0 = lock_then(sorter)
    for k in range(40):                  # three yellow disks drift back up the belt
        frame = make_frame([(150, 180 - 3 * k, "yellow"), (320, 190 - 3 * k, "yellow"),
                            (490, 175 - 3 * k, "yellow")], r=40, seed=k)
        sorter.process(frame, t0 + k / FPS)
    assert sorter.settled
    assert sorter.calibration.angle_deg == pytest.approx(90, abs=5)


def test_disks_seen_only_briefly_do_not_teach_the_belt(taught):
    """A fast blurred disk seen in 2-3 frames gives a noisy size; two of those in a row
    unsettled the belt on the rig. A disk needs 5 detections to teach the belt."""
    sorter = make_sorter(taught)
    t0 = lock_then(sorter)
    k = 0
    for _ in range(2):                   # a 20%-too-big disk crossing in 3 frames, twice
        for y in (20, 68, 116):
            sorter.process(make_frame([(320, y, "purple")], r=48, seed=k), t0 + k / FPS)
            k += 1
        for _ in range(35):              # then 1.2 s of empty belt so its track expires
            sorter.process(make_frame([], r=48, seed=k), t0 + k / FPS)
            k += 1
    assert sorter.settled


def twin_run(monkeypatch, taught, offsets, every=1):
    """One disk moving down a pinned belt at 20 px a frame, plus extra detections at
    offsets (px behind it along the belt), present every `every` frames. Returns events."""
    import disk_sorter.sorter as sorter_mod
    cfg = Config()
    cfg.gates.positions_mm = list(GATES)
    cfg.detection.radius, cfg.detection.min_r, cfg.detection.max_r = "manual", 30, 50
    cfg.tracking.direction = "down"
    fresh = Classifier(CLASSES, unknown_threshold=20)
    for lab, label in zip(taught.labs, taught.labels):
        fresh.teach([lab], label)
    s = Sorter(cfg, fresh, FakeOut())
    yellow = taught.labs[taught.labels.index("yellow")]
    state = {}
    monkeypatch.setattr(sorter_mod, "detect", lambda *a, **k: state["dets"])
    frame = np.zeros((480, 640, 3), np.uint8)
    events = []
    for i in range(30):
        y = 20 + 20 * i
        dets = [(320, y, 40, yellow)]
        if i % every == 0:
            dets += [(320, y - off, 40, yellow) for off in offsets if y - off > 0]
        state["dets"] = dets
        events += s.process(frame, i / FPS)
    return events


@pytest.mark.parametrize("every", [1, 2])
def test_a_smeared_disk_with_two_circle_fits_is_sorted_once(monkeypatch, taught, every):
    """At speed a yellow disk smears into a capsule and gets a circle at each end, about
    1.6 radii apart (rig, run 5). The second fit made its own track and was sorted again."""
    events = twin_run(monkeypatch, taught, [64], every)
    assert [e.label for e in events] == ["yellow"]


def test_touching_disks_are_both_sorted(monkeypatch, taught):
    events = twin_run(monkeypatch, taught, [80])           # 2 radii: two real disks
    assert [e.label for e in events] == ["yellow", "yellow"]


@pytest.mark.parametrize("mm_s", [SPEED_MM_S, 30.0])   # the lead stays in WINDOW
def test_gates_past_the_searched_region_open_when_the_disk_arrives(taught, mm_s):
    # The rig searches only below its gates (the servos and arms in view made every
    # frame take ~200 ms). A disk is lost where the search ends, so the gates are timed
    # from its position and speed when last seen: at 20 mm/s it is unseen for ~2.5 s.
    r, angle = 25, 90
    sorter = make_sorter(taught)
    sorter.cfg.detection.region = [0, 0, 640, 240 + int(5 * ppm(r))]   # to s = +5 mm
    disks = learners_then(ROUTED, r)
    speed = ppf(r, mm_s)
    log = run(sorter, disks, angle, r, speed,
              frames_until(disks, angle, r, speed, GATES[-1] + 25))
    check_routing(log, disks, routed=range(len(LEARNERS), len(disks)))
    assert log[-1][0] == 0                    # every gate closed after the last disk
