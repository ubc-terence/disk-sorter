# disk-sorter

A webcam colour sorter for 24.65 mm coin-like disks (6.3 mm tall) travelling down a conveyor.
A Mac runs the vision and decides when each gate opens. An ESP32-C3 Super Mini drives two servo gates.

```
 belt direction ──────────────────────────────────────────────▶
 ┌──────────────────────────────────────────────┐
 │  ○   ○    ○ ─ classify line ─ gate 1 ─ gate 2 │ ──▶ end bin
 └──────────────────────────────────────────────┘     (purple + unknown)
   camera view: it covers the classify line and BOTH gates
```

The camera must see the classify line and both gate pivots. The host works out where each disk is in millimetres, so the camera height, tilt and mounting angle don't need to be exact.

How it works:

1. **Detect.** `HoughCircles` finds each disk within the belt area (`[detection] region`), using edges by brightness, by colour saturation, or both merged (`channel`; the rig uses `"both"`). The search always covers a wide radius range, so disks are still seen after the camera moves. Circles without a real edge most of the way round their rim (`min_rim`) are dropped, and circles closer than 1.5 radii count as one disk. A frame where more than 5% of the view is edges (a hand or sleeve over the camera) is skipped, because searching it can take seconds.
2. **Learn scale and direction.** From moving disks the host learns the disk radius in pixels, which gives the px/mm scale (the known 24.65 mm diameter), and the belt's travel direction in the image. Once locked, only disks within 25% of the learned radius (`radius_tol`) are sorted; moving disks keep feeding the learning (see **Learning** below), so after a remount to a new height the scale re-learns by itself within about 8 disks. Press **r** to force it.
3. **Track.** A centroid tracker follows each disk between frames and averages the **Lab** colour of its **centre** (the inner 50% of its radius), which avoids the rim, shadows and edge glare. Speed is measured over a time window. A disk too new to have a speed of its own, or lost for a few frames (motion blur), is predicted at the belt's current speed for up to 0.4 s. On a moving belt a disk is never matched behind where a lost one was last seen.
4. **Classify.** When a disk crosses the **classify line** (`classify_mm`, default 30 mm before the image centre), its averaged colour is matched against the taught samples by **nearest neighbour**. If the nearest sample is further than `unknown_threshold`, the disk is labelled `unknown`. Each disk is classified once. A fast disk smeared into a capsule can get a circle at each end; a track that stays within 1.85 radii of an already-classified one is the same disk and is skipped, so it isn't sorted twice.
5. **Open the gate when the disk arrives.** Every frame the host checks each disk's position and speed against each gate's position (`[gates] positions_mm`) and works out which gates should be open. A classified disk that is no longer seen keeps moving at its last measured speed until it has passed the last gate. On the rig the search area stops short of the gates, because the servos and arms in view slowed the circle search to about 5 fps. So the gates are timed from where each disk was last seen and how fast it was going: **the belt must keep a steady speed** from there to the gates. A disk lost while leaving the search area is never matched to a later disk that reaches the same edge.
6. **Send.** The host sends `G<mask>` to the ESP32 whenever the mask changes, and again every 0.2 s as a heartbeat. The board only moves the servos.

**Learning.** After each launch or remount, the first ~3 disks are used for learning and go to the end bin, whatever their colour. The overlay shows `LEARNING n/3` until the belt locks. Press **r** to restart learning (for example after moving the camera). If the camera is moved mid-run (a new height, angle or both), the overlay shows `RELEARNING (not sorting)` as soon as most of the last 3 disks disagree with what was learned (radius off by more than 15%, or direction off by more than 15°). Once colours are taught, only disks of a taught colour count, so hands and other objects in view don't cause a relearn; a disk must be seen at least 5 times to count, and disks going backwards on a settled belt (a jam, or the belt reversed) are ignored. A camera turned by more than 90° is therefore not noticed: press **r** after such a remount. Until the learning follows the new disks, nothing is routed and disks go to the end bin. A belt stopped right after a remount relearns nothing, so press **r** once it runs again.

## Setup

Use **Python 3.14 from python.org** (3.11 or newer works for the sorter itself). On macOS 26 the launcher needs the Tk 9 that comes with it: with older Pythons' Tk 8.6, clicks in the launcher only register now and then.

```sh
cd ~/disk-sorter
python3.14 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pip install -e .
.venv/bin/pytest            # 262 tests on synthetic images, simulated belts and the launcher helpers
```

**Windows** (in PowerShell, from the project folder; written from the code, not yet tried on a Windows PC). Install Python 3.11 or newer from python.org, then:

```powershell
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\pip install -e .
.venv\Scripts\pytest
```

Wherever this README says `.venv/bin/python`, use `.venv\Scripts\python`. The board's port is `COM5` or similar (see Device Manager → Ports) instead of `/dev/cu.usbmodem*`. Allow desktop apps in **Settings → Privacy & security → Camera**.

**Camera permission (macOS):** the first run triggers a permission prompt for your terminal app. If it was denied, enable it in **System Settings → Privacy & Security → Camera**, then restart the terminal. Until then, OpenCV prints `not authorized to capture video`.

**Find the EMEET's index.** This Mac also has a FaceTime camera and an iPhone Continuity Camera, and the numbering can change when devices come and go. On the rig the EMEET has been camera 0. The launcher's **Preview cameras** does the same as the command below.

```sh
.venv/bin/python -m disk_sorter --list-cameras    # writes camera_0.jpg, camera_1.jpg, ...
```

Put the EMEET's number in `config.toml` → `[camera] index`, or pass `--camera N`.

## Wiring (ESP32-C3 Super Mini, two servos)

| Servo wire        | Connect to                                         |
|-------------------|----------------------------------------------------|
| Gate 1 signal     | GPIO 3                                             |
| Gate 2 signal     | GPIO 4                                             |
| Servo + (red)     | **separate 5 V supply, ≥ 2 A**                     |
| Servo − (brown)   | supply GND **and** a C3 GND pin (common ground)    |

- **Don't power the servos from the C3's 5 V pin.** When an SG90/MG90 starts or stalls it can draw 0.5 to 1 A. Two of them on the Mac's USB port cause brown-outs, which show up as random resets and dropped serial. Put a 470 to 1000 µF capacitor across the servo supply.
- A 3.3 V signal drives almost all hobby servos fine.
- **Avoid these pins:** GPIO 2, 8 and 9 (strapping pins; 8 is also the onboard LED), and 18 and 19 (USB).
- The C3 connects to the Mac by its USB-C port only. It appears as `/dev/cu.usbmodem*` (`COM…` on Windows).

## Firmware

The firmware has no timing to tune. `firmware/include/config.h` holds only:

- servo pins, pulse widths, and the rest and divert angles the board uses at power-up. The host replaces those angles with `config.toml` → `[gates] rest_deg` / `divert_deg` as soon as it connects, and again after any board reset
- the watchdog timeout (`WATCHDOG_MS`, 500 ms)

Gate positions and timing live on the host, in `config.toml` → `[gates]`.

The default routing is yellow → gate 1, blue → gate 2, and purple → end bin. **Unknown disks also go to the end bin**, because 2 gates plus a pass-through gives only 3 bins. To keep the unknowns separate you'd need a third gate, or you can re-run the end bin. Change the routing in `config.toml` → `[gates] routes`.

```sh
cd firmware
pio test -e native                      # 11 unit tests of the parsers, line reader and watchdog, on the Mac
pio run -t upload                       # build and flash (add --upload-port /dev/cu.usbmodemXXXX)
pio device monitor                      # then type: ?   PING   T1   T2   G1   G3   G0
```

If the upload can't find the board, hold **BOOT**, tap **RESET**, release BOOT, and upload again.

`T1` and `T2` swing a gate for one second. To tune the angles, use the launcher's **Servos** panel (see **Launcher**); no re-flash is needed.

### Serial protocol (115200 baud)

| Host → board  | Meaning                                                                   |
|---------------|---------------------------------------------------------------------------|
| `G3`          | desired gate state: bit g-1 set = gate g open. `G3` opens gates 1 and 2   |
| `G0`          | all gates closed                                                          |
| `PING`        | board replies `PONG`                                                      |
| `T1`, `T2`    | swing that gate for 1 s (wiring check; ignores the mask and watchdog)     |
| `A1 10 70`    | set gate 1's rest (10°) and divert (70°) angles; the servo moves at once  |
| `M1R`, `M1D`  | hold gate 1 at rest / divert for 5 s, then follow the mask again          |
| `?`           | board prints its pins, current angles and watchdog                        |

The host sends `G<mask>` whenever the mask changes and every `heartbeat_s` (0.2 s). The board replies `ACK G<mask>` only when the mask changes, `ERR …` for a bad command (a line over 63 characters is dropped whole with `ERR line too long`), and prints `disk sorter gate controller ready` at boot. The host prints these as `board: …`.

**Watchdog:** if no `G` line arrives for 500 ms, the board closes all gates and prints `watchdog: gates closed`. A crashed or unplugged host can't leave a gate stuck open.

## Running

```sh
.venv/bin/python -m disk_sorter                 # sort (opens the serial port if configured)
.venv/bin/python -m disk_sorter --calibrate     # with the calibration overlay
.venv/bin/python -m disk_sorter --no-serial     # vision only
```

Set `[serial] port` in `config.toml` to the board's port. Run `ls /dev/cu.usbmodem*` to find it. If the port is empty or can't be opened, the sorter prints a warning and keeps running without it.

| Key   | Action                                                                              |
|-------|-------------------------------------------------------------------------------------|
| 1 2 3 | teach every disk in view right now as yellow / purple / blue                        |
| t     | cycle *teach-on-crossing* (off → yellow → purple → blue → off)                      |
| u / c | undo the last teach / clear all samples                                             |
| k     | toggle the calibration overlay                                                      |
| r     | reset the learned belt scale and direction (restarts learning)                      |
| g N   | set gate N to the one disk held in view (saved to `config.toml`)                     |
| p     | print the colour separation report                                                  |
| q     | quit                                                                                |

Samples are saved to `samples.json` after every change and loaded at startup.

### Launcher

Double-click **`Disk Sorter.command`** in Finder (**`Disk Sorter.bat`** on Windows), or run `.venv/bin/python -m disk_sorter.gui`.
Pick the camera (**Preview cameras** saves and opens a snapshot from each), the board port
(the list shows USB serial ports, the ESP32 first; **↻** refreshes it; or tick **No board**),
then **Start**. The video still opens in its own window and the
keys there still work; the launcher's buttons send the same commands and its log shows
the sorter's output. **Stop** (or closing the launcher) quits the sorter. Your choices are
remembered in `.launcher.json`. Lines worth noticing are shown in red: `stall at …`,
warnings, `conflict at gate N`, board errors and the watchdog, and refused set-gates. The log
keeps the newest 2,000 lines.

**Servos** sets each gate's angles in degrees. **Start** is the rest position (closed, disks pass) and **End** is the divert position (across the belt). Each button sends that gate's two angles to the board and holds it at that position for 5 s. Changing a box (its arrows, or typing a number and pressing Return) does the same, so you can nudge an angle and watch the arm. **Save angles** writes `rest_deg` and `divert_deg` to `config.toml`. Unsaved changes are lost when the sorter stops. Like the other controls, this panel only works while the sorter is running, because the sorter is what talks to the board.

**Gates** sets each gate's distance (mm from the image centre, positive downstream) and its arm's **in** and **out** times (see **Tune the timing** below). **Set**, or Return in a box, applies all three and saves them to `config.toml`, with the same checks as set-gate: gates in order and past the classify line, times 0–2 s. While the sorter runs it takes effect at once. With the sorter stopped, the launcher writes the file itself. The boxes refresh after every set-gate.

**Set gate N here** (or `g` then the gate number in the video window): once the belt is
locked, hold one disk at that gate's pivot and click. The gate moves to the disk at once
and only the `positions_mm` line in `config.toml` is rewritten. It refuses, with the
reason in the log, if the belt isn't locked, there isn't exactly one disk in view, or the
gates would be out of order or upstream of the classify line.

## Calibrating

Redo step 4 whenever you move a gate. Steps 1 to 3 only need a re-check after you change the camera or the lighting, because scale and direction are learned again by themselves.

1. **Fix the lighting first.** OpenCV on macOS can't lock exposure, white balance or focus on most webcams. The sorter tries anyway and prints a `warning: camera: could not set …` line for each control the driver refuses. Expect to see these, so stable lighting does the job instead: use diffuse LED light, shade the area from windows, and avoid overhead point lights that reflect off the disks. If your camera exposes UVC controls, a macOS UVC control app (for example the open-source *CameraController*) may be able to lock them. Set them before starting the sorter.
2. **Point the camera** roughly straight down so the disks look round, not oval. Make sure the classify line is **well inside the frame**. The gates may be beyond the view: once a disk is classified it is carried on at its speed until it has passed them (on the rig gate 2 is at 180 mm, past the top of the frame). The belt direction can be anything: it is learned.
   - **Set the belt area.** Put the belt's pixel box in `[detection] region` as `[x0, y0, x1, y1]` (the rig: `[315, 340, 985, 720]`, the belt below the gate servos and arms). Without it, rails and wiring beside the belt, and the servos above it, slowed the rig to 4–5 fps and taught it false directions. Set it again whenever the camera moves.
3. **Run `--calibrate`** and run some disks past. The overlay shows `LEARNING n/3`, then `locked r=… px/mm dir …°`. Check that the px/mm and direction look right.
   - If the learning picks the wrong radius or direction, pin them. For the radius, set `[detection] radius = "manual"` with `min_r` and `max_r`; the overlay's `suggest min_r=… max_r=…` line gives values. Set `min_dist` to about the disk diameter in pixels (2 × radius). For the direction, set `[tracking] direction` to `"down"`, `"up"`, `"left"`, `"right"` or an angle in degrees.
4. **Measure the gate positions.** Once locked, the overlay shows `s=NN mm` on each disk: its position along the belt, in mm from the image centre (positive is downstream). Hold a disk at each gate's pivot and read `s`, then put the two values in `[gates] positions_mm` (gate 1 first). A ruler measurement works too. A gate beyond the view can't be read this way: measure it with a ruler from a point you can read, or adjust it in the launcher's **Gates** panel until disks land in the right bin. A small shift from remounting the camera is tolerated. If the classify line falls outside the frame, or outside `[detection] region`, the console and the overlay show a warning.
5. **Check the speed.** Run the belt: each tracked disk shows `#id v=NN mm/s` above its label: its speed along the belt over the last second. Time a disk with a ruler and stopwatch to confirm the reading.
6. **Tune the timing on the real rig**, per gate, in the launcher's **Gates** panel (`[gates] in_s` / `out_s`).
   - **In** is how many seconds before the disk's front edge reaches the pivot the arm is told to swing in. It has to cover the servo's swing (about 0.1 s) and the host's frame delay. If disks hit the arm or slip past before it's across, raise it. If the arm swings in too early and blocks the disk ahead, lower it.
   - **Out** is how many seconds the arm stays in after the disk's back edge has passed the pivot. Raise it if the arm swings back while the disk is still on it.
   - `margin_mm` adds a fixed gap before and after every disk. It's the only gap for a stopped disk.

## Teaching colours

- **Belt stopped:** place several disks of *one* colour in view, at different spots in the frame, and press that colour's number. Repeat for each colour. Teach 5 to 10 disks per colour, spread over the frame, because the lighting varies across it.
- **Belt running:** press **t** until the status line shows `TEACH ON CROSSING: yellow`. Run a batch of yellow disks; each one is taught as it crosses the line and is **not** sorted. Press **t** to move on to the next colour, and cycle back to off when done.
  - This is the better way on the rig: each disk is taught as the camera sees it at the classify line, where it is later classified. Under the rig's lighting yellow is washed out to nearly white in the upper half of the view, and teaching it there is what makes it reliable.
  - Teach only one colour per batch. A wrong sample is removed with **u** (one per press, newest first).

**Judging separation:** in calibration mode, or by pressing **p**, you see two kinds of number:

- **spread** is how far a colour's samples are from their own average.
- **gap** is the closest distance between samples of two different colours.

Set `unknown_threshold` above every spread and well below every gap. Yellow is far from both other colours, but **purple and blue are the closest pair**. On clean synthetic disks they're only about 36 apart, against a spread of 6 to 8, which is why the default threshold is 20. On the real rig, check the purple-blue gap first. If it's small, the lighting is usually the cause: under warm light, purple shifts towards red, and under cool light it shifts towards blue, onto the blue disks.

- `l_weight` below 1 makes classification depend mostly on hue (a, b) rather than brightness, so glare and exposure drift matter less.
- If two colours differ mainly in lightness, raise `l_weight`.

## Troubleshooting

**Glare / bright spots on disks**
- Centre-only sampling already skips the rim. If the centre itself shows a hotspot, the light is reflecting straight back into the lens: move it to the side, use two lights at about 45°, or diffuse it with baking paper. A polarising filter helps with glossy disks.
- Lower `centre_frac` (for example to 0.35) to sample a smaller area.
- Glare raises L much more than a and b, so keep `l_weight` low.

**Colours drift over minutes, or vary between the edge and the centre of the frame**
- The camera's auto exposure and white balance are adjusting, which macOS usually won't let OpenCV turn off. Keep the lighting constant, and keep large bright or dark objects out of the frame: a white hand reaching in shifts auto exposure.
- Re-teach under the current conditions (`c`, then teach again), or add samples taken at both the edge and the centre of the frame.
- Rising `unknown` counts are the first sign of drift.

**Missed circles**
- The learned radius may be wrong. Press **r** to relearn, or pin it with `[detection] radius = "manual"` and the `min_r`/`max_r` that `--calibrate` suggests.
- Low contrast: on a grey belt, a disk with similar *brightness* to the belt has no edge in grayscale. Set `[detection] channel = "chroma"` to find disks by colour saturation instead, which suits saturated disks on a grey belt, or `"both"` to search each and merge them (used on the rig: dark blue and purple are as bright as the green belt, and glare turns yellow white).
- Lower `param1` (edge strength) and `param2` (votes) to find more circles; raise them if circles appear where there are no disks. The rig uses 60 and 20 (defaults 100 and 30).
- Motion blur on a fast belt smears the edges. Add more light (the camera then uses a shorter exposure). Lowering the resolution doesn't raise the frame rate on the EMEET: it delivers 30 fps at every size. On the rig every disk was classified up to about 730 mm/s; above that is untested, and purple, found in the fewest frames, is likely to fail first.
- Two touching disks can merge into one circle or into none. Space the disks out at the feeder.

**A disk is sorted twice, or not at all**
- Each track is classified once. If a disk is lost for longer than `max_missed_s`, or jumps further than `max_jump` (in disk diameters) from where it was predicted, it starts a new track. Raise `max_jump`, or improve the frame rate.
- A disk first seen *past* the classify line is never classified, so it goes to the end bin. Keep the line well inside the frame.
- A fast disk smeared into a capsule may get two circles. A second track within 1.85 radii of an already-classified one is treated as the same disk. If one disk is still sorted twice at high speed (the two circles are further apart), slow the belt.
- The first ~3 disks after launch are for learning and go to the end bin. This is expected: wait for `locked`.
- `RELEARNING (not sorting)` means recent disks don't match the learned size or direction, usually because the camera moved. It clears by itself after a few more disks. If it keeps flickering with the camera untouched, the disks' measured radius or travel direction is noisy. Once colours are taught, only disks of a taught colour that were seen at least 5 times teach the belt, and disks going backwards on a settled belt are ignored, so hands, pushed disks and a reversed belt shouldn't trigger it.
- A disk outside the learned size (radius ± `radius_tol`) shows `ignored r=NN` and is not sorted. If every disk shows it, the camera height changed: learning catches up within about 8 disks, or press **r**.

**Disks reach the wrong bin, or a gate hits the disk**
- Check `[gates] positions_mm`. Hold a disk at each gate pivot and read `s=NN mm` again, or adjust it in the launcher's **Gates** panel. Gates beyond the view are timed from each disk's last measured speed, so the belt must run at a steady speed.
- If the gate swings too late or too early, tune its **in** and **out** times in the launcher's **Gates** panel (`[gates] in_s`, `out_s`), and `margin_mm`.
- The `gates:` status line shows which gates the host wants open. Compare it with what the servos do.

**`conflict at gate N` in the console**
- Two disks are near gate N at once, and one of them wants that gate and the other doesn't, so one disk is misrouted. Space the disks out at the feeder, or slow the belt.

**Low frame rate, or false circles beside the belt**
- Set `[detection] region` in `config.toml` to the belt, as `[x0, y0, x1, y1]` pixels. Anything outside it is ignored. Set it again after moving the camera. If the camera image is smaller than expected, the sorter stops with `region … is outside the camera image`.
- The camera gives at most 30 fps. If one pass of the loop takes longer than a frame (33 ms), it waits for the next one and the rate drops to 15 fps. On the rig a pass takes about 20 ms: detection 8–10 ms, showing the window about 11–15 ms.
- On a Mac laptop, plug in the charger and turn off Low Power Mode.

**`VIEW BLOCKED OR TOO BUSY`**
- More than 5% of the view is edges, usually a sleeve or hand close to the camera. Searching such a frame for circles can take seconds, so it is skipped and no disks are found in it. If it shows all the time, set `region` to the belt.

**The video freezes for a moment**
- Any frame that takes over 0.5 s prints a `stall at …` line in the launcher log, naming the slowest step: `camera` (waiting for the camera), `detect`, `output` (printing, board), `display` (drawing, showing), `window` (macOS/Windows window events) or `commands`. The line appears once the freeze is over. If the screen froze but no line appears, the sorter's loop kept running and the freeze was elsewhere.

**Serial**
- `could not open /dev/cu.usbmodem…`: the port name changes between USB sockets. Check `ls /dev/cu.usbmodem*`, and close `pio device monitor`, since only one program can hold the port at a time.
- The C3 resets when the port opens: the host keeps DTR and RTS low to avoid this. If it still happens, the firmware just prints `disk sorter gate controller ready` and carries on.
- `watchdog: gates closed` means the board stopped hearing the host for 500 ms. If it appears while the sorter is running, check the cable and that the host isn't stalling.
- No serial output at all: the firmware must be built with `ARDUINO_USB_CDC_ON_BOOT=1`, which `platformio.ini` sets.

## Layout

```
config.toml                 tunables, loaded at startup (--config to use another file)
src/disk_sorter/
  __main__.py               python -m disk_sorter entry point
  app.py                    preview window, keys, calibration overlay, stall log
  gui.py                    launcher window: camera / board, buttons, log
  sorter.py                 per-frame pipeline: detect → track → classify → open gates
  calibration.py            learns disk radius, px/mm scale and belt direction
  gates.py                  which gates should be open, from disk positions
  camera.py                 capture and exposure / white balance / focus locking
  detection.py              belt region, gray/chroma/both edges, HoughCircles, rim check, centre Lab sampling
  classification.py         nearest-neighbour classifier, unknown threshold, samples.json
  tracking.py               centroid tracker, time-window velocity, belt-speed prediction
  serial_out.py             G<mask> protocol and heartbeat, degrades gracefully without a port
tests/                      pytest, synthetic coloured disks on grey
firmware/                   PlatformIO project for the ESP32-C3 Super Mini
docs/                       flowcharts (draw.io), launcher design and plan, project logs
Disk Sorter.command / .bat  double-click to open the launcher (macOS / Windows)
```
