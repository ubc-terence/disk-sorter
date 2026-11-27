# Camera-Tolerant Sorting Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Learn disk scale and belt angle from moving disks, and open each gate from the host when the camera sees the disk arrive, so remounts, slow belts and stops all work.

**Architecture:** Detection runs a wide radius search, filtered by a learned radius. A `BeltCalibration` learns radius and direction from upstream tracks and yields a `BeltFrame` that maps pixels to mm along the belt from the image centre. The tracker uses time-based loss and re-linking. `Sorter` classifies at a classify line and calls the pure `gate_mask()` each frame. `SerialOut` sends `G<mask>` on change plus a 200 ms heartbeat. The firmware drives servos from the mask with a 500 ms watchdog.

**Tech Stack:** Python 3.11, OpenCV, NumPy, pytest; PlatformIO / Arduino-ESP32 3.x, Unity for native tests.

**Spec:** `docs/superpowers/specs/2026-11-26-auto-scale-direction-design.md`

## Global Constraints

- Disk diameter **24.65 mm** everywhere (config default, `config.toml`, README).
- Positions along the belt are **mm from the image centre, positive downstream**.
- Learning: rolling window **15**, locked at **≥ 3** contributions; contribution needs net displacement **≥ 1 disk diameter**.
- Radius filter after lock: `learned_r × (1 ± 0.25)`; `min_dist = 1.5 × learned_r`; wide search `8 px` to `min(h, w) // 4`.
- Tracking: `max_jump = 1.5` diameters, `max_missed_s = 1.0`, `speed_window_s = 1.0`; velocity needs ≥ 0.3 s of history.
- Classify line `classify_mm = -30`. Gates default `positions_mm = [40.0, 90.0]`, `routes = {yellow = 1, purple = 2}`, `lead_s = 0.15`, `latency_s = 0.08`, `margin_mm = 5.0`, `hold_mm = 5.0`, `heartbeat_s = 0.2`.
- No gate opens until calibration is locked.
- Firmware watchdog **500 ms** → all gates closed.
- `config.toml` must equal `Config()` defaults (existing test `test_repo_config_matches_defaults`).
- Run Python tests with `.venv/bin/pytest`; firmware tests with `cd firmware && pio test -e native`.

## Review Focus

1. **Disk first seen already past the classify line** (camera remounted near the gates, or a disk dropped in mid-frame): it must get no class, open no gate and not crash. Test in Task 6.
2. **Camera stall / long gap between frames** (USB hiccup, laptop sleep): all tracks expire, the mask returns to 0 on the next frame, and a stalled app stops the heartbeat so the watchdog closes gates. Tests in Tasks 6 and 8.
3. **Someone drags a disk backwards or sideways upstream:** one contrary contribution must not flip the learned direction. Test in Task 2.
4. **Two touching disks near a gate with different routes:** the gate follows the leading disk and a conflict is reported. Test in Task 5.
5. **Bad config values** such as `direction = 400`, `direction = "sideways"`, a route to gate 3 with 2 gates, or a route naming an unknown class: rejected at load time with a clear `ValueError`. Test in Task 1.

---

### Task 1: Config

**Files:**
- Modify: `src/disk_sorter/config.py`
- Modify: `config.toml`
- Test: `tests/test_config_serial.py`

**Interfaces:**
- Produces:
  - `DetectionConfig` gains `radius: str = "auto"`, `search_min_r: int = 8`, `radius_tol: float = 0.25` (keeps `min_r`, `max_r`, `min_dist` for manual).
  - `TrackingConfig` becomes: `direction: str | float = "auto"`, `classify_mm: float = -30.0`, `max_jump: float = 1.5`, `max_missed_s: float = 1.0`, `speed_window_s: float = 1.0`, `disk_diameter_mm: float = 24.65`, `learn_window: int = 15`, `learn_min: int = 3`. Removed: `trigger_line`, `max_jump_px`, `max_missed`.
  - New `GatesConfig`: `positions_mm: list[float] = [40.0, 90.0]`, `routes: dict[str, int] = {"yellow": 1, "purple": 2}`, `lead_s = 0.15`, `latency_s = 0.08`, `margin_mm = 5.0`, `hold_mm = 5.0`, `heartbeat_s = 0.2`; `Config.gates: GatesConfig`.

- [ ] **Step 1: Write the failing tests**

```python
def test_direction_accepts_names_and_degrees(tmp_path):
    for v, ok in [('"auto"', True), ('"left"', True), ("30", True), ("-90.5", True),
                  ('"sideways"', False), ("400", False)]:
        p = tmp_path / "c.toml"; p.write_text(f"[tracking]\ndirection = {v}\n")
        if ok: load_config(p)
        else:
            with pytest.raises(ValueError, match="direction"): load_config(p)

def test_routes_validated(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[gates]\nroutes = { yellow = 3 }\n")
    with pytest.raises(ValueError, match="gate 3"): load_config(p)
    p.write_text("[gates]\nroutes = { green = 1 }\n")
    with pytest.raises(ValueError, match="green"): load_config(p)

def test_radius_mode_validated(tmp_path):
    p = tmp_path / "c.toml"; p.write_text('[detection]\nradius = "big"\n')
    with pytest.raises(ValueError, match="radius"): load_config(p)

def test_disk_diameter_default():
    assert Config().tracking.disk_diameter_mm == 24.65
```

Update `test_partial_config_overrides_only_given_keys` to keep working. Delete `test_message_format` and rewrite the two `SerialOut` tests in Task 8.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_config_serial.py -v`. Expected: the new tests FAIL.

- [ ] **Step 3: Implement.** Valid `direction` values are `auto`/`down`/`up`/`left`/`right`, or a number in [-360, 360]. `radius` is `auto` or `manual`. Each route's gate is in `1..len(positions_mm)`, and each route key is in `classification.classes`. Rewrite `config.toml` to document every new key with a one-line comment, in the existing style.

- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_config_serial.py -v`. Expected: PASS, including `test_repo_config_matches_defaults`.

- [ ] **Step 5: Commit** `git commit -am "config: auto radius/direction, gates section, 24.65 mm disks"`

---

### Task 2: Belt calibration and frame

**Files:**
- Create: `src/disk_sorter/calibration.py`
- Test: `tests/test_calibration.py`

**Interfaces:**
- Consumes: `TrackingConfig`, `DetectionConfig` (Task 1).
- Produces:
  - `BeltFrame` (frozen dataclass): `centre: tuple[float, float]`, `u: tuple[float, float]` (unit), `px_per_mm: float`; methods `s_mm(x, y) -> float`, `point(s_mm, across_mm=0.0) -> tuple[float, float]` (pixels, for drawing).
  - `BeltCalibration(tcfg: TrackingConfig, dcfg: DetectionConfig)`: `add(radius_px: float, displacement: tuple[float, float]) -> None`, `reset() -> None`; properties `locked: bool`, `radius_px: float | None`, `direction: tuple[float, float] | None`, `angle_deg: float | None`, `progress: tuple[int, int]` (contributions, `learn_min`); `frame(shape) -> BeltFrame | None` (centre = image centre; `px_per_mm = 2 * radius_px / disk_diameter_mm`).
  - Pinned values: `radius = "manual"` gives `radius_px = (min_r + max_r) / 2`. The direction names map to angles (right 0°, down 90°, left 180°, up 270°) and a number is an angle; `u = (cos θ, sin θ)`. Each pinned quantity counts as locked without contributions.

- [ ] **Step 1: Write failing tests** (`tests/test_calibration.py`):
  - `test_locks_after_three`: 2 adds give `locked is False` and `progress == (2, 3)`; the 3rd gives locked, `radius_px == 40` (adds of 39, 40, 41) and `angle_deg ≈ 90` (displacements `(0, 50)`).
  - `test_any_angle`: displacements at 30° give `angle_deg ≈ 30 ± 1`; at 225° give `≈ 225 ± 1` (or `-135`, normalise to [0, 360)).
  - `test_one_backwards_drag_does_not_flip`: 5 adds at `(0, 50)` then 1 at `(0, -50)` give `angle_deg ≈ 90 ± 5`.
  - `test_window_rolls_to_new_mount`: 15 adds at r=40/90°, then 9 at r=60/0°, give `radius_px == 60` and `angle_deg ≈ 0 ± 15`.
  - `test_pinned_values`: `direction=30` and `radius="manual"` (min_r 30, max_r 50) give locked with no adds, `radius_px == 40`, `angle_deg ≈ 30`.
  - `test_frame_mm`: a `BeltFrame((320, 240), (0, 1), 2.0)` gives `s_mm(320, 300) == 30.0`, `s_mm(500, 240) == 0.0`, `point(30) == (320, 300)`.
  - `test_reset` clears to unlocked.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_calibration.py -v`. Expected: FAIL (module missing).

- [ ] **Step 3: Implement.** Use `deque(maxlen=learn_window)` for radii and unit vectors. Radius is the median; direction is the normalised mean of the unit vectors.

- [ ] **Step 4: Run** the same command. Expected: PASS.

- [ ] **Step 5: Commit** `git add src/disk_sorter/calibration.py tests/test_calibration.py && git commit -m "calibration: learn disk radius and belt direction"`

---

### Task 3: Detection with auto radius

**Files:**
- Modify: `src/disk_sorter/detection.py`
- Test: `tests/test_detection.py`

**Interfaces:**
- Consumes: `DetectionConfig` (Task 1).
- Produces: `detect(bgr, cfg: DetectionConfig, learned_r: float | None = None) -> list[tuple[int, int, int, np.ndarray]]`. `radius="manual"` uses the config limits as today. `"auto"` searches `search_min_r`..`min(h, w) // 4` with `min_dist = 1.5 * learned_r` if known, else `search_min_r * 2`. With `learned_r` set, it keeps only `r` within `learned_r * (1 ± radius_tol)`.

- [ ] **Step 1: Write failing tests:**
  - `test_auto_finds_any_size`: frames with r = 25, 40, 60 under `radius="auto"` and `learned_r=None` each find exactly 1 circle, with `|r - R| ≤ 4`.
  - `test_auto_filters_to_learned_radius`: a frame with disks of r=25 and r=40, `learned_r=40`, gives only the 40 one.
  - Existing tests set `cfg.detection.radius = "manual"` in the `cfg` fixture (`tests/conftest.py`).

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_detection.py -v`. Expected: the new tests FAIL.

- [ ] **Step 3: Implement** `detect_circles(bgr, cfg, learned_r=None)` and pass `learned_r` through `detect`.

- [ ] **Step 4: Run** the same command. Expected: PASS.

- [ ] **Step 5: Commit** `git commit -am "detection: wide search with learned-radius filter"`

---

### Task 4: Tracker (time-based, re-linking)

**Files:**
- Modify: `src/disk_sorter/tracking.py` (rewrite)
- Test: `tests/test_tracking.py` (new)

**Interfaces:**
- Consumes: `TrackingConfig` (Task 1).
- Produces:
  - `Track`: `id: int`, `points: deque[(t, x, y)]` (trimmed to `speed_window_s`, but always ≥ 2 points), `first: (t, x, y)`, `radii: list[int]`, `labs: list[np.ndarray]`, `last_seen: float`, `label: str | None = None`, `classified: bool = False`, `contributed: bool = False`, `done: bool = False`. Properties `pos`, `radius` (median), `mean_lab`, `displacement -> (dx, dy)` (pos − first). Method `velocity(min_span_s=0.3) -> (vx, vy) | None` (least squares over `points`).
  - `CentroidTracker(cfg)`: `update(detections, t, max_jump_px: float) -> list[Track]` returns tracks seen this frame. `tracks: list[Track]` includes recently lost ones; `reset()`.
  - Matching: a candidate pair's distance is `min(dist to predicted, dist to last pos)`, gated by `max_jump_px`; greedy by distance as today. A track is dropped when `t - last_seen > max_missed_s`. A lost track predicts from its last velocity, capped to its `last_seen + 0.2 s`, so a stopped or vanished disk is looked for where it was.

- [ ] **Step 1: Write failing tests:**
  - `test_slow_disk_speed`: a disk moving 0.5 px/frame at 30 fps for 60 frames, with ±1 px noise (seeded RNG), gives `velocity()[1] ≈ 15 px/s ± 3`.
  - `test_stopped_disk_keeps_track_and_reads_zero`: move for 30 frames, then 60 frames static; same `id` throughout, `|v| < 2 px/s`.
  - `test_vanish_and_relink`: a disk at rest that is absent for 0.5 s (15 frames) then present at the same spot keeps the same `id` and label (set `label = "yellow"` before).
  - `test_expires_after_max_missed_s`: absent for 1.1 s, then the track is gone and a new id is issued.
  - `test_two_disks_side_by_side_keep_ids`: two disks 2.2 diameters apart, moving in parallel, keep their ids.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_tracking.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run** the same command. Expected: PASS.

- [ ] **Step 5: Commit** `git add -A src/disk_sorter/tracking.py tests/test_tracking.py && git commit -m "tracking: time-window velocity, time-based loss, re-linking"`

---

### Task 5: Gate decisions

**Files:**
- Create: `src/disk_sorter/gates.py`
- Test: `tests/test_gates.py`

**Interfaces:**
- Consumes: `GatesConfig` (Task 1).
- Produces:
  - `DiskState` dataclass: `s_mm: float`, `v_mm_s: float`, `r_mm: float`, `gate: int | None` (1-based).
  - `gate_mask(disks: list[DiskState], gcfg: GatesConfig) -> tuple[int, list[int]]` returns the mask (bit g−1 = gate g open) and the gate numbers with a conflict.
  - Rules, per gate g at position P: a disk is *passed* when `s_mm - r_mm > P + hold_mm`, and *due* when not passed and `P - (s_mm + r_mm) ≤ max(v_mm_s, 0) * (lead_s + latency_s) + margin_mm`. Among due disks, the **leading** one (max `s_mm`) decides: the gate opens iff its `gate == g`. A conflict is when the due set at g holds both a disk routed to g and one not routed to g.

- [ ] **Step 1: Write failing tests** (gates at [40, 90], r_mm 12.3):
  - `test_closed_when_far`: s=−20, v=50, gate 1 gives mask 0.
  - `test_opens_with_lead`: s=12, v=50 (gap 40−24.3=15.7; reach 50×0.23+5=16.5) gives mask 1. s=10 gives 0.
  - `test_stopped_disk_waits`: s=20, v=0 (gap 7.7 > 5) gives 0; s=23, v=0 (gap 4.7) gives 1.
  - `test_closes_after_pass`: s=58, gate 1 (58−12.3=45.7 > 45) gives 0; s=57 gives 1.
  - `test_gate2_routes`: s=62, v=50, gate 2 (gap 90−74.3=15.7) gives mask 2; a disk with gate None at any s gives 0.
  - `test_negative_velocity_treated_as_stopped`: s=20, v=−30 gives 0.
  - `test_conflict_leading_disk_wins`: disk A gate 1 at s=25 and disk B gate None at s=27, both due at gate 1, give mask 0 and conflicts `[1]`; swap the s values and get mask 1, conflicts `[1]`.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_gates.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement** `gate_mask` as a pure function.

- [ ] **Step 4: Run** the same command. Expected: PASS.

- [ ] **Step 5: Commit** `git add src/disk_sorter/gates.py tests/test_gates.py && git commit -m "gates: open by observed disk position"`

---

### Task 6: Sorter pipeline

**Files:**
- Modify: `src/disk_sorter/sorter.py`
- Modify: `tests/conftest.py` (add a belt helper)
- Test: `tests/test_sorter.py` (rewrite)

**Interfaces:**
- Consumes: `detect` (Task 3), `BeltCalibration`/`BeltFrame` (Task 2), `CentroidTracker`/`Track` (Task 4), `DiskState`/`gate_mask` (Task 5), `Classifier`, and `SerialOut.set_gates(mask, t) -> str | None` (Task 8; tests use a fake).
- Produces:
  - `Sorter(cfg, classifier, out)` with `process(frame, t) -> list[SortEvent]`; attributes `calibration`, `tracker`, `detections`, `belt: BeltFrame | None`, `mask: int`, `conflicts: list[int]`, `teach_label`; `reset_learning()`.
  - `SortEvent`: `track: Track`, `label: str`, `distance: float`, `gate: int | None`, `taught: bool`. One event is emitted when a track is classified.
  - Per frame:
    1. `detect(frame, cfg.detection, calibration.radius_px if locked else None)`.
    2. `tracker.update(..., max_jump_px = max_jump * 2 * (radius_px or median detected r or 20))`.
    3. For each live, not `done` track: if not `contributed` and `|displacement| ≥ 2 * track.radius` and (unlocked or `s < positions_mm[0] - disk_diameter_mm`), call `calibration.add(track.radius, displacement)` and set `contributed`.
    4. If `belt`: append the Lab to `labs` only while `s < classify_mm`. Classify once, when `s ≥ classify_mm`, if `belt.s_mm(*first[1:]) < classify_mm` (otherwise mark `classified` with no label). In teach mode, teach and leave `label=None`.
    5. Mark `done` when `s - r_mm > positions_mm[-1] + hold_mm`.
    6. Build `DiskState`s for classified, not-done tracks seen within `max_missed_s`, with `v_mm_s = dot(velocity, u) / px_per_mm` (0 if None). Call `gate_mask`; when unlocked, the mask is 0. Then `out.set_gates(mask, t)`.

- [ ] **Step 1: Add** `belt_frames(disks, angle_deg, r, px_per_frame, frames, size=(480, 640), stops=())` to `tests/conftest.py`. It yields `(frame, t)` at 30 fps; disks are `(offset_along_px, offset_across_px, colour)` relative to the entry edge on an angled axis through the centre; `stops` is a list of `(start_frame, end_frame)` during which the belt doesn't move.

- [ ] **Step 2: Write failing tests** with a taught classifier and fake out recording `(t, mask)`:
  - `test_first_three_disks_open_nothing` (90°, r=40).
  - `@pytest.mark.parametrize("angle,r", [(0,40),(30,40),(90,25),(225,60)]) test_each_disk_opens_its_gate_only_at_the_gate`: 6 disks (2 of each colour). After the 3 learning disks, the yellow ones open gate 1 and the purple ones gate 2, blue opens none, and each opening happens only while that disk's `s` is within [P − 25, P + 20] mm.
  - `test_slow_belt` (0.5 px/frame): same assertions.
  - `test_stop_before_gate`: the belt stops while a yellow disk is at s=10 mm, for 3 s. Gate 1 stays 0 throughout the stop, then opens after the restart.
  - `test_disk_first_seen_past_classify_line_is_ignored`: a disk appears at s=0 and moves on. No event, mask stays 0, no exception.
  - `test_long_frame_gap_closes_gates`: a gate is open, the next frame comes 2 s later with no disks, and the mask is 0.
  - `test_downstream_motion_not_learned`: after lock at 90°, a disk past the last gate moving at 0° doesn't change `calibration.angle_deg` (±2).
  - `test_teach_on_crossing`: as in today's version, the count goes up by 1 and no gate opens.

- [ ] **Step 3: Run** `.venv/bin/pytest tests/test_sorter.py -v`. Expected: FAIL.

- [ ] **Step 4: Implement** `Sorter` as specified.

- [ ] **Step 5: Run** `.venv/bin/pytest -v`. Expected: all PASS.

- [ ] **Step 6: Commit** `git commit -am "sorter: calibrate, classify at line, drive gates by position"`

---

### Task 7: App overlay and keys

**Files:**
- Modify: `src/disk_sorter/app.py`

**Interfaces:**
- Consumes: `Sorter` (Task 6), `BeltFrame.point` (Task 2).

- [ ] **Step 1: Implement:**
  - Status line 1: `fps`, `serial: on|off`, samples. Line 2: `LEARNING n/3` or `locked r=NNpx N.NN px/mm dir NNN°`, then `gates: 1 2` (open ones) or `gates: closed`. Line 3: sorted counts.
  - Overlay: belt arrow from the centre; the classify line and each gate line drawn across the belt via `BeltFrame.point(s, ±60 mm)`, with gate lines thick and green when open. Each disk is labelled with its class and `s=NN mm`.
  - Keys: `r` calls `sorter.reset_learning()` and prints `learning reset`. Remove `w` (the wide search is now always on) and update `KEYS`. Print `conflict at gate g` once per new conflict, and each `SortEvent` as `disk #id: label d=.. -> gate g | end bin`.
  - In calibration mode, show the suggested manual `min_r`/`max_r` from the learned radius.

- [ ] **Step 2: Verify** `.venv/bin/python -m disk_sorter --no-serial --calibrate` opens the window with the status lines, and `r` and `q` work. (Manual: needs a camera.)

- [ ] **Step 3: Commit** `git commit -am "app: belt overlay, gate state, learning status"`

---

### Task 8: Serial gate protocol (host)

**Files:**
- Modify: `src/disk_sorter/serial_out.py`
- Test: `tests/test_config_serial.py`

**Interfaces:**
- Produces: `format_gates(mask: int) -> str` (`"G3\n"`) and `SerialOut(port, baud, heartbeat_s=0.2)`. `set_gates(mask, t) -> str | None` writes when the mask changes or `t - last_sent ≥ heartbeat_s`, and returns the line written (or that would be written without a port); otherwise it returns None. `poll()` and `close()` are unchanged. `send()` is removed.

- [ ] **Step 1: Write failing tests:**
  - `test_gate_format`: `format_gates(0) == "G0\n"`, `format_gates(3) == "G3\n"`.
  - `test_set_gates_change_and_heartbeat`: `SerialOut("")`. `set_gates(1, 0.0) == "G1\n"`; `set_gates(1, 0.1) is None`; `set_gates(1, 0.25) == "G1\n"`; `set_gates(0, 0.26) == "G0\n"`.
  - Keep the degraded-port tests, using `set_gates`.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_config_serial.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement.** Wire `heartbeat_s` from `cfg.gates.heartbeat_s` in `app.run`.

- [ ] **Step 4: Run** `.venv/bin/pytest -v`. Expected: all PASS.

- [ ] **Step 5: Commit** `git commit -am "serial: G<mask> protocol with heartbeat"`

> Order note: Task 6's tests use a fake `out` with `set_gates`, so Task 8 can land before or after Task 6. Execute 8 before 6 to keep the full suite green at every commit.

---

### Task 9: Firmware: mask-driven gates with watchdog

**Files:**
- Delete: `firmware/lib/GateScheduler/`, `firmware/test/test_gate_scheduler/`
- Create: `firmware/lib/GateControl/GateControl.h`, `GateControl.cpp`
- Create: `firmware/test/test_gate_control/test_gate_control.cpp`
- Modify: `firmware/src/main.cpp`, `firmware/include/config.h`

**Interfaces:**
- Produces (Arduino-free):
  - `bool parseGateMask(const char* line, uint8_t numGates, uint8_t& mask)` accepts `G<n>` with `0 ≤ n < 2^numGates` and an optional trailing `\r`.
  - `class Watchdog { explicit Watchdog(uint32_t timeoutMs); void feed(uint32_t now); bool expired(uint32_t now) const; }`, which is expired before the first feed and is wrap-safe.
- `config.h`: remove `CLASS_TO_GATE`, `GATE_DISTANCE_MM`, `DEFAULT_TRAVEL_MS`, `DISK_DIAMETER_MM`, `LATENCY_MS`, `LEAD_MS`, `HOLD_MS`, `DEFAULT_PASS_MS`, `MIN_SPEED_MM_S`; add `WATCHDOG_MS = 500`.
- `main.cpp`:
  - `G<mask>` feeds the watchdog and sets the gates, replying `ACK G<mask>` only when the mask changes (the heartbeat would otherwise spam at 5 Hz).
  - Watchdog expiry with any gate open closes all gates and prints `watchdog: gates closed`.
  - `T<g>` holds gate g open for 1 s regardless of mask and watchdog.
  - `PING` and `?` stay (`?` prints pins, angles, watchdog).
  - Update the header comment.

- [ ] **Step 1: Write failing native tests:** `G0`/`G1`/`G3` parse with 2 gates; `G4`, `G`, `G1x`, `C1`, `""` are rejected; `"G2\r"` is accepted. Watchdog: expired before feed; fed at 1000 → not expired at 1499, expired at 1500; wrap: fed at `0xFFFFFF00` → not expired at `0x00000010`.

- [ ] **Step 2: Run** `cd firmware && pio test -e native`. Expected: FAIL (missing lib).

- [ ] **Step 3: Implement** the lib and `main.cpp` changes.

- [ ] **Step 4: Run** `pio test -e native` (PASS), then `pio run` (the firmware builds).

- [ ] **Step 5: Commit** `git add -A firmware && git commit -m "firmware: drive gates from host mask with 500 ms watchdog"`

---

### Task 10: README

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Update:**
  - Use 24.65 mm throughout.
  - The How-it-works steps become: detect (wide) → learn scale/direction → track → classify at the classify line → open the gate when the disk arrives.
  - Replace the diagram with the camera covering the classify line and both gates.
  - Calibrating: measure each gate's pivot in mm from the image centre (use the overlay's `s=` readout on a disk held at the pivot), set `[gates] positions_mm`, and use the `LEARNING n/3` status and the `r` key.
  - Serial protocol: replace with `G<mask>`, heartbeat and watchdog.
  - Firmware section: drop the timing constants. Keys table: drop `w`, add `r`.
  - Troubleshooting: replace the trigger-line/timing items with gate-position and conflict items.

- [ ] **Step 2: Verify** with `grep -n "24.3\|trigger_line\|GATE_DISTANCE\|C2 48" README.md`. Expected: no matches.

- [ ] **Step 3: Commit** `git commit -am "docs: README for camera-tolerant sorting"`
