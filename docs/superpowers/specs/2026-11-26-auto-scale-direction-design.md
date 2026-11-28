# Camera-tolerant sorting: auto scale, auto direction, gates opened by sight

## Intent

The camera gets remounted at slightly different heights, angles and spots. Today each
remount means re-entering `min_r`/`max_r`/`min_dist` and `direction` by hand, and a
diagonal belt can't be tracked at all. Belts may also run very slowly, or stop and restart
with disks on them; today the ESP32 counts down `distance / speed` from the moment a disk
crosses the trigger line, so a stop after the line mistimes the gate.

The camera can see the gates. So instead of dead-reckoning, the host watches every disk
up to its gate and opens the gate when the disk actually gets there. Belt speed never
matters, only where each visible disk is and how it is moving right now.

## Goals

- Disk size in pixels (camera height) is learned automatically and keeps adapting.
- Belt direction at **any angle** is learned automatically and keeps adapting.
- Gates open by observed disk position, so any speed, including stop and restart, works.
- Only disks **upstream of their gate** drive learning and gate decisions; motion after a
  gate (diverted or tumbling disks) is ignored.
- Every learned value can be pinned in `config.toml` as a manual override.

## Non-goals

- Automatic location of the gates in the image (markers, ArUco). Gate positions are
  hardcoded in mm from the image centre (see Gates); a slight remount shift is tolerated.
- Clutter rejection beyond basics. On the real belt, nothing else looks like a disk.
- Belt speed measurement, belt encoders.

## Anti-goals

- Opening a gate on a guess while uncalibrated. Until scale and direction are locked, no
  gate opens; disks fall through to the end bin, and the console says `learning`.
- A gate left open forever if the Mac or the USB link dies.

## Approaches considered

For camera tolerance:
- **A. Learn from moving disks (chosen).** No extra hardware, adapts mid-run. Costs the
  first 3 disks after each start.
- B. ArUco marker on the rig: instant, but needs a printed tag in view.
- C. Key-press calibration at startup: simple but manual after every remount.

For gate timing:
- **Host watches disks to the gate and sends open/close (chosen).** Exact under any speed
  profile, because it uses what the camera sees. Firmware becomes simpler.
- Firmware dead-reckoning from one speed reading (today): breaks on stops.
- Firmware odometer fed with belt speed: needs belt speed even with no disk in view.

## Decisions confirmed with the user (2026-11-26)

1. **Gate positions** are set once in `config.toml` as mm along the belt from the image
   centre (`[gates] positions_mm`), measured with a ruler. Survive height and rotation
   changes; a slight remount shift is tolerated.
2. **Disk colour is fixed at the classify line**, 30 mm before the image centre
   (`classify_mm = -30`), so the class is known well before gate 1.
3. **Routing moves to the host** (`[gates] routes`: yellow → gate 1, purple → gate 2,
   everything else → end bin). The firmware no longer knows about classes.
4. **Vanishing disks are re-linked**: a detection reappearing within 1 diameter of a track
   lost less than `max_missed_s` ago continues that track and keeps its class.

## Design

### Geometry: belt frame of reference

Everything is expressed along the belt: a unit vector `u` (direction of travel) and a
position `s = dot(p − centre, u) / px_per_mm` in **mm from the image centre**, positive
downstream. `px_per_mm = 2 × learned_r / 24.65`. A remount at a new height or angle changes
`u` and `px_per_mm`; positions in mm stay the same.

### Detection

With `[detection] radius = "auto"` (new default), HoughCircles runs over a wide range
(`search_min_r` = 8 px to a quarter of the short frame side) so a remount at a new height is
still seen. Once the scale is locked, detections outside `learned_r × (1 ± 0.25)` are
dropped, and `min_dist` becomes `1.5 × learned_r`. `radius = "manual"` uses the existing
`min_r`/`max_r`/`min_dist`.

### Tracking

Centroid tracker, as today, with:
- `max_jump` in disk diameters (default 1.5), so it scales with height.
- Track loss in seconds (`max_missed_s`, default 1.0) rather than frames.
- **Re-linking**: a new detection that appears where a recently lost track was (within
  1 diameter, within `max_missed_s`) continues that track, keeping its class. A disk sitting
  still under glare that flickers out keeps its identity.
- Velocity: least-squares over a **time window** (`speed_window_s`, default 1.0 s), so a
  slow disk's few px/s aren't swamped by ±1 px centre jitter. A stopped disk reads ≈ 0.

### Learning (`calibration.py`, new)

Fed only from tracks **upstream of the first gate** (`s < gate_1 − 1 diameter`). A track
contributes once, when it has travelled at least 1 disk diameter (net displacement, not
speed, so slow disks qualify and stops don't matter): its median radius, and the unit
vector of its net displacement. Rolling windows of the last 15 contributions: scale =
median radius, direction = normalised mean vector. Locked at ≥ 3 contributions. A remount
mid-run re-converges in about 8 disks.

**Settled** (added after review): locked, and most of the last `learn_min` contributions
agree with the learned values (radius within 10%, direction within 15°). Right after a
remount it is false, including while the median radius sits halfway between old and new
size. While unsettled nothing is routed: no gate opens, and disks crossing the classify
line go unrouted to the end bin; every moving disk feeds learning. The status line shows
`RELEARNING (not sorting)`.

### Classification

Each track accumulates its centre Lab colour only while upstream of the **classify line**
(`classify_mm`, default −30 mm, i.e. 30 mm before the image centre). When it crosses that
line its class is fixed, once. Teach-on-crossing uses the same line.

### Gates

`[gates] positions_mm = [x1, x2]`: each gate's pivot along the belt, in mm from the image
centre (measured once with a ruler; survives height and rotation changes). `routes` maps
class to gate as the firmware's `CLASS_TO_GATE` does today (yellow → 1, purple → 2, others
→ end bin); the routing moves to the host.

Each frame, for each gate, the host decides **open** or **closed**:
- A disk *wants* gate g if its class routes to g and it hasn't passed g yet.
- It is *due* when its leading edge is within reach:
  `s_gate − (s + r_mm) ≤ max(v, 0) × (lead_s + latency_s) + margin_mm`
  (defaults: lead 0.15 s, latency 0.08 s, margin 5 mm). A stopped disk is due only once
  it's actually within `margin_mm`, so the gate waits for it.
- The gate is open while any disk wanting it is due, and closes once that disk's trailing
  edge is `hold_mm` (default 5 mm) past the pivot, or the disk has been lost for
  `max_missed_s` near the gate (it was diverted out of view).
- Conflict: a disk *not* routed to g that is due at g while g is open (two disks
  touching) is logged as `conflict at gate g`; the gate favours the leading disk.

Once a disk passes its gate, or the last gate, its track is dropped from all decisions
and learning.

### Serial protocol (new)

Host → board, sent on change and re-sent every 200 ms as a heartbeat:
`G<mask>`: bit g−1 set = gate g open; `G0` closes all; e.g. `G1`, `G2`, `G3`.

Board → host: `ACK G<mask>`, `ERR …`, `ready`.

Firmware: drives servos straight from the mask. **Watchdog**: no valid line for 500 ms →
close all gates. `T1`/`T2`/`?`/`PING` test commands stay. The `C<class> <speed>` path,
`GateScheduler` timing, `GATE_DISTANCE_MM`, `DEFAULT_TRAVEL_MS`, `MIN_SPEED_MM_S` are
removed; the native tests cover the parser and watchdog instead.

### Overrides (`config.toml`)

- `[detection] radius = "auto" | "manual"`
- `[tracking] direction = "auto" | "down" | "up" | "left" | "right" | <degrees>`
  (degrees: 0 = right, 90 = down, image convention)
- A pinned value skips learning for that quantity.

### Disk size

Diameter 24.65 mm (was 24.3) in `config.toml`, the config default and the README. The
6.3 mm height needs no setting: the camera measures the top face, so px/mm is correct at
that plane, and gate distances are measured to disk centres.

### App

Status line: `LEARNING 2/3` or `locked r=31px 2.55 px/mm dir 87°`, plus `gates: 1 open`.
Overlay: belt arrow, classify line, and each gate drawn as a line across the belt, lit
when open; each disk shows class and `s` in mm. Key `r` resets learning. Learning starts
fresh each launch.

## Tests

Synthetic belts (no camera, fake serial) at radii 25/40/60 px and angles 0°/30°/90°/225°:
- first 3 disks open no gate; after that each disk opens exactly its gate, only while it
  is at the gate, and the others stay shut;
- slow belt (0.5 px/frame) and **stop-and-restart** with a disk between the classify line
  and its gate: gate stays shut while the disk is stopped short, opens as it arrives;
- disk flickers out for 0.5 s on the gate: keeps its class, no double action;
- disks moving after the gate (sideways, backwards) don't change learned direction or scale;
- mid-run change of radius and angle re-converges;
- manual overrides behave as before.
Firmware native tests: mask parsing, watchdog closes gates after 500 ms of silence.

## Left to the builder

Window sizes and thresholds above are starting values; tune if tests show a need.
