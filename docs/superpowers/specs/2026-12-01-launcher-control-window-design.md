# Launcher and control window — design

## Intent

Start and drive the sorter without typing commands or memorising keys, while
keeping the sorter's real-time loop (and therefore gate timing) exactly as it is.

## Approaches considered

1. **Launcher only** — pick options, start the sorter, show its console. Video and
   keys stay in the OpenCV window. Smallest, but controls remain keyboard-only.
2. **Full control panel** — video embedded in a GUI with buttons. Requires rewriting
   `run()`, moving the camera loop off the main thread (risky with macOS camera
   capture), and per-frame image conversion; timing regressions would only show on
   the rig.
3. **Launcher + control window (chosen)** — a separate Tkinter process starts the
   sorter as a subprocess, sends key-equivalent commands over stdin, and shows its
   output. The OpenCV window and loop timing are unchanged.

## Design

- `src/disk_sorter/gui.py`, run with `python -m disk_sorter.gui` or the
  double-clickable `Disk Sorter.command` at the repo root.
- Controls: camera index dropdown + "Preview cameras" (runs `--list-cameras`, opens
  the snapshots with `open`); board port dropdown from `/dev/cu.usbmodem*` with
  refresh and a "No board" checkbox; calibration overlay checkbox; Start / Stop.
- While running: Teach Yellow / Purple / Blue (`1`/`2`/`3`, one button per configured
  class), Teach-on-crossing cycle (`t`), Undo (`u`), Clear (`c`, confirmed), Overlay
  toggle (`k`), Relearn belt (`r`), Colour report (`p`). Buttons are disabled when
  the sorter is not running.
- Log pane shows the sorter's stdout/stderr (run with `-u`), read on a background
  thread and appended via Tk's `after` polling.
- Stop sends `q`; if the process has not exited in ~3 s it is terminated. Closing the
  launcher stops the sorter.
- Last camera/port/options saved to `.launcher.json` (git-ignored).

### Sorter changes

- New `--port PATH` overrides `[serial] port` (the launcher never edits config.toml).
- New `--stdin-commands`: a daemon thread reads stdin lines into a queue; the main
  loop drains it each frame next to `waitKey`.
- Key handling moves out of `run()` into one `handle_command(ch, ...)` used by both
  keys and stdin; it returns whether to quit. Behaviour of every key is unchanged.
- Stdin lines are fed through `handle_command` one character at a time, so a
  button can send a two-key sequence such as `g1`.

### Setting gate positions from the rig

- Press `g` then a gate number (key sequence in the video window, or the launcher's
  **Set gate 1 here** / **Set gate 2 here** buttons, which send `g1` / `g2`). While a
  gate number is pending the status line shows `SET GATE: press 1-N`; any other key
  cancels.
- The sorter takes the one in-band disk currently detected and uses its position
  along the belt (`belt.s_mm`, rounded to 0.5 mm) as that gate's position.
- Refused, with the reason printed, when: the belt is not locked; not exactly one
  in-band disk is in view; the gate numbers would no longer be strictly ascending;
  gate 1 would not be downstream of the classify line. Same rules as `load_config`,
  shared through one checker.
- On success the value applies immediately (view warnings recompute as today) and
  only the `positions_mm = [...]` line in `[gates]` of the config file is rewritten,
  keeping its trailing comment and everything else in the file. If that line or
  section is missing it is added. config.toml stays the single source of truth.

## Non-goals

Embedded video; editing config.toml settings other than gate positions (lead_s,
latency_s and the rest stay hand-edited); any change to sorting logic.

## Testing

- Unit: `handle_command` for each command; stdin reader feeding a queue; `--port`
  override; set-gate success and each refusal; config line rewrite keeps comments
  and other lines; launcher command-line building and port listing (no Tk window needed).
- Manual on the rig: fps with and without the launcher is the same; buttons act
  like keys; Stop and closing the launcher leave no sorter process.
