# disk-sorter

A webcam colour sorter for 24.3 mm coin-like disks travelling down a conveyor.
A Mac runs the vision. An ESP32-C3 Super Mini drives two servo gates.

```
 belt direction ─────────────────────────────────────────────────▶
   camera view          trigger      gate 1 (yellow)   gate 2 (purple)   end bin
 ┌──────────────┐        line            ╲                 ╲            (blue + unknown)
 │  ○   ○    ○  │──────── │ ─────────────── ╲ ──────────────── ╲ ───────────▶
 └──────────────┘         │◀── 150 mm ─────▶│                  │
                          │◀── 250 mm ──────────────────────────▶│
```

How it works:

1. **Detect.** `HoughCircles` finds each disk in the frame.
2. **Sample.** The mean **Lab** colour of the disk's **centre** (the inner 50% of its radius) is taken, which avoids the rim, shadows and edge glare.
3. **Track.** A centroid tracker follows each disk between frames and averages its colour.
4. **Classify.** When a disk's centre crosses the **trigger line**, its averaged colour is matched against the taught samples by **nearest neighbour**. If the nearest sample is further than `unknown_threshold`, the disk is labelled `unknown`. Each disk triggers once.
5. **Measure speed.** The tracker measures the disk's speed in mm/s. The known 24.3 mm diameter gives the px/mm scale, so this works at any camera height and any belt speed.
6. **Send.** The host sends `C<class> <speed>` to the ESP32. The ESP32 knows how far each gate is from the trigger line, so it computes when the disk will arrive and opens the right gate at that moment.

## Setup

```sh
cd ~/disk-sorter
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pip install -e .
.venv/bin/pytest            # 28 tests on synthetic images
```

**Camera permission (macOS):** the first run triggers a permission prompt for your terminal app. If it was denied, enable it in **System Settings → Privacy & Security → Camera**, then restart the terminal. Until then, OpenCV prints `not authorized to capture video`.

**Find the EMEET's index.** This Mac also has a FaceTime camera and an iPhone Continuity Camera, and the numbering can change when devices come and go.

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
- The C3 connects to the Mac by its USB-C port only. It appears as `/dev/cu.usbmodem*`.

## Firmware

All the physical settings are in `firmware/include/config.h`:

- servo pins and angles
- which class goes to which gate
- the distance from the trigger line to each gate
- latency and lead times

The default routing is yellow → gate 1, purple → gate 2, and blue → end bin. **Unknown disks also go to the end bin**, because 2 gates plus a pass-through gives only 3 bins. To keep the unknowns separate you'd need a third gate, or you can re-run the end bin.

```sh
cd firmware
pio test -e native                      # 8 unit tests of the parser and gate timing, on the Mac
pio run -t upload                       # build and flash (add --upload-port /dev/cu.usbmodemXXXX)
pio device monitor                      # then type: ?   PING   T1   T2   C1 50
```

If the upload can't find the board, hold **BOOT**, tap **RESET**, release BOOT, and upload again.

`T1` and `T2` swing a gate for one second. Use them to set `REST_ANGLE`/`DIVERT_ANGLE` before connecting the gate arms.

### Serial protocol (115200 baud, one line per disk)

| Host → board  | Meaning                                                                 |
|---------------|-------------------------------------------------------------------------|
| `C2 48.5`     | class 2 (purple) crossed the trigger line now; belt speed 48.5 mm/s     |
| `C2`          | the same, but speed unknown: the board uses `DEFAULT_TRAVEL_MS`         |
| `C0 …`        | unknown colour: pass-through                                            |

Class numbers follow `classes` in `config.toml` (1 = yellow, 2 = purple, 3 = blue). The board replies `ACK …` or `ERR …`, and the host prints those as `board: …`.

**Gate timing:**

- travel time = `GATE_DISTANCE_MM / speed − LATENCY_MS`
- the gate opens `LEAD_MS` before the disk's leading edge arrives
- it closes `HOLD_MS` after the trailing edge has passed

If two disks for the same gate overlap in time, the gate simply stays open for both.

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
| w     | in calibration, toggle a wide radius search                                         |
| p     | print the colour separation report                                                  |
| q     | quit                                                                                |

Samples are saved to `samples.json` after every change and loaded at startup.

## Calibrating

Redo this whenever you change the camera height, the lighting or the belt.

1. **Fix the lighting first.** OpenCV on macOS can't lock exposure, white balance or focus on most webcams. The sorter tries anyway and prints a `warning: camera: could not set …` line for each control the driver refuses. Expect to see these, so stable lighting does the job instead: use diffuse LED light, shade the area from windows, and avoid overhead point lights that reflect off the disks. If your camera exposes UVC controls, a macOS UVC control app (for example the open-source *CameraController*) may be able to lock them. Set them before starting the sorter.
2. **Point the camera** straight down so the disks look round, not oval. Set `[tracking] direction` to the way disks move across the *image* (`down`, `up`, `left` or `right`).
3. **Run `--calibrate`** and put a few disks in view.
   - If no circles are drawn, press **w** for the wide radius search.
   - The status lines show the median radius, the px/mm scale and a suggestion such as `suggest min_r=27 max_r=41`. Copy these into `[detection]`.
   - Set `min_dist` to about the disk diameter in pixels (2 × radius).
4. **Mark the trigger line.** Note where the yellow trigger line falls on the physical belt. Measure from there to each gate's pivot and put the distances in `GATE_DISTANCE_MM` in `firmware/include/config.h`.
5. **Check the speed readout.** Run the belt: each tracked disk shows `#id NN mm/s`. Time a disk with a ruler and stopwatch to confirm the reading.
6. **Tune the timing on the real rig.**
   - If disks hit the gate's arm, it opened too late: increase `LEAD_MS` or `LATENCY_MS`.
   - If disks slip past before the gate opens, decrease them.

## Teaching colours

- **Belt stopped:** place several disks of *one* colour in view, at different spots in the frame, and press that colour's number. Repeat for each colour. Teach 5 to 10 disks per colour, spread over the frame, because the lighting varies across it.
- **Belt running:** press **t** until the status line shows `TEACH ON CROSSING: yellow`. Run a batch of yellow disks; each one is taught as it crosses the line and is **not** sorted. Press **t** to move on to the next colour, and cycle back to off when done.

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
- The radius limits are wrong for the current camera height. Use `--calibrate` and **w**.
- Low contrast: on a grey belt, a disk with similar *brightness* to the belt has no edge in grayscale. Set `[detection] channel = "chroma"` to find disks by colour saturation instead, which suits saturated disks on a grey belt.
- Lower `param2` (for example to 22) to find more circles; raise it if circles appear where there are no disks.
- Motion blur on a fast belt smears the edges. Add more light (the camera then uses a shorter exposure), or lower the resolution for a higher frame rate.
- Two touching disks can merge into one circle or into none. Space the disks out at the feeder.

**A disk is sorted twice, or not at all**
- Each track fires once. If a disk jumps further than `max_jump_px` between frames, it starts a new track. Raise `max_jump_px`, or improve the frame rate. The tracker predicts each disk's next position from its speed, so steady motion is followed well.
- A disk first seen *past* the trigger line is never sent. Keep the line well inside the frame, at about 0.5 to 0.7.

**Disks reach the wrong bin**
- Check the board's `ACK` lines: `open in N ms` should match the travel time you observe.
- `(default timing)` means no speed was measured, which happens when a disk was seen for too few frames. Move the trigger line further into the frame.

**Serial**
- `could not open /dev/cu.usbmodem…`: the port name changes between USB sockets. Check `ls /dev/cu.usbmodem*`, and close `pio device monitor`, since only one program can hold the port at a time.
- The C3 resets when the port opens: the host keeps DTR and RTS low to avoid this. If it still happens, the firmware just prints `ready` and carries on.
- No serial output at all: the firmware must be built with `ARDUINO_USB_CDC_ON_BOOT=1`, which `platformio.ini` sets.

## Layout

```
config.toml                 tunables, loaded at startup (--config to use another file)
src/disk_sorter/
  __main__.py               python -m disk_sorter entry point
  app.py                    preview window, keys, calibration overlay
  sorter.py                 per-frame pipeline: detect → track → classify → send
  camera.py                 capture and exposure / white balance / focus locking
  detection.py              HoughCircles + centre Lab sampling
  classification.py         nearest-neighbour classifier, unknown threshold, samples.json
  tracking.py               centroid tracker, line crossing, mm/s speed
  serial_out.py             line protocol, degrades gracefully without a port
tests/                      pytest, synthetic coloured disks on grey
firmware/                   PlatformIO project for the ESP32-C3 Super Mini
```
