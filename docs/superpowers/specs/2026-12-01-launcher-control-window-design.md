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

- New `--port PATH` overrides `[serial] port` (config.toml is never rewritten).
- New `--stdin-commands`: a daemon thread reads stdin lines into a queue; the main
  loop drains it each frame next to `waitKey`.
- Key handling moves out of `run()` into one `handle_command(ch, ...)` used by both
  keys and stdin; it returns whether to quit. Behaviour of every key is unchanged.

## Non-goals

Embedded video; editing config.toml settings; any change to sorting logic.

## Testing

- Unit: `handle_command` for each command; stdin reader feeding a queue; `--port`
  override; launcher command-line building and port listing (no Tk window needed).
- Manual on the rig: fps with and without the launcher is the same; buttons act
  like keys; Stop and closing the launcher leave no sorter process.
