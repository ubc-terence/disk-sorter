# Launcher and Control Window Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Tkinter window that starts the sorter as a subprocess, sends it key-equivalent commands, and shows its output, without changing the sorter's loop timing.

**Architecture:** The sorter gains `--port` and `--stdin-commands`; its key handling moves into one `handle_command` used by both `cv2.waitKey` and a stdin queue. A separate process, `disk_sorter.gui`, builds the command line, runs `python -u -m disk_sorter ...`, writes command lines to its stdin and pipes stdout/stderr into a log pane.

**Tech Stack:** Python 3.11, Tkinter 8.6 (stdlib), OpenCV, pytest.

**Spec:** `docs/superpowers/specs/2026-12-01-launcher-control-window-design.md`

## Global Constraints

- No new dependencies (Tkinter is stdlib; it works in `.venv`, Tk 8.6).
- Without `--stdin-commands`, the sorter behaves exactly as today; every key keeps its current behaviour.
- `config.toml` is never written by the launcher; overrides go via CLI flags.
- Launcher state file: `.launcher.json` at the repo root, git-ignored.
- Stop: send `q`, wait ~3 s, then terminate. Closing the launcher stops the sorter.
- Pure logic in `gui.py` must be importable and testable without opening a Tk window.

## Review Focus

- Sorter exits on its own (camera fails, `q` pressed in the video window) → launcher notices, re-enables Start, disables command buttons.
- stdin closes (launcher killed) → sorter's reader thread ends quietly; sorter keeps running and is still quittable with `q` in the video window.
- Unknown or blank stdin line → ignored, no crash.
- A teach digit beyond the configured class count (e.g. `4` with 3 classes) → ignored, same as the key today.
- Board unplugged / no `/dev/cu.usbmodem*` → port list empty; Start with no port and "No board" unchecked still runs (sorter warns and continues, as today).

---

### Task 1: Sorter — `handle_command`, `--stdin-commands`, `--port`

**Files:**
- Modify: `src/disk_sorter/app.py` (move key branch of `run()` into `handle_command`; add stdin queue)
- Modify: `src/disk_sorter/__main__.py`
- Test: `tests/test_commands.py` (new)

**Interfaces:**
- Produces:
  - `app.handle_command(ch: str, sorter: Sorter, state: dict, save: Callable[[], None]) -> bool` — returns `True` to quit. `state` holds `"calibrate": bool`; `teach_cycle` derived from `sorter.cfg.classification.classes`. Commands: `"q"`, `"1"`..`"9"`, `"t"`, `"u"`, `"c"`, `"k"`, `"r"`, `"p"`; anything else → `False`, no effect.
  - `app.start_stdin_reader(stream=sys.stdin) -> queue.Queue[str]` — daemon thread puts each stripped non-empty line's first character on the queue; ends silently at EOF.
  - `app.run(cfg, calibrate=False, use_serial=True, stdin_commands=False)`.
  - CLI: `--port PATH` sets `cfg.serial.port`; `--stdin-commands` passes through to `run`.

- [ ] **Step 1: Write failing tests** in `tests/test_commands.py`, building a real `Sorter(Config(), Classifier(...), out)` with a stub `out` (`set_gates`, `poll`, `connected`) as `tests/test_sorter.py` does:
  - `test_quit`: `handle_command("q", ...) is True`.
  - `test_teach_cycle`: `"t"` four times → `sorter.teach_label` goes `"yellow"`, `"purple"`, `"blue"`, `None`.
  - `test_overlay_toggle`: `state={"calibrate": False}`, `"k"` → `state["calibrate"] is True`.
  - `test_reset_learning_called`: monkeypatch `sorter.reset_learning` to record a call; `"r"` → called once.
  - `test_unknown_and_out_of_range_ignored`: `"x"`, `"4"`, `""` each return `False` and leave `clf.counts()` unchanged.
  - `test_clear_saves`: after teaching one sample, `"c"` → counts all zero and `save` called.
  - `test_stdin_reader`: `start_stdin_reader(io.StringIO("1\n\nr\n"))` → queue yields `"1"`, `"r"` (use `get(timeout=1)`), then is empty.
  - `test_port_flag`: monkeypatch `disk_sorter.__main__.run` to capture `cfg`; `main(["--port", "/dev/cu.x", "--stdin-commands"])` → `cfg.serial.port == "/dev/cu.x"` and `stdin_commands=True` passed.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_commands.py -v` — expect FAIL (`handle_command` not defined).

- [ ] **Step 3: Implement.** In `run()`, replace the `if key == ...` chain with `ch = chr(key) if key != 255 else ""`, then `if handle_command(ch, ...) : break`; when `stdin_commands`, also drain the queue each frame with `get_nowait()` and stop on `True`. Messages printed stay identical. `calibrate` is read from `state["calibrate"]`.

- [ ] **Step 4: Run** `.venv/bin/pytest -q` — expect all tests (existing 88 + new) PASS.

- [ ] **Step 5: Commit** `feat: stdin commands and --port for the sorter`.

### Task 2: Launcher logic (no window)

**Files:**
- Create: `src/disk_sorter/gui.py` (pure helpers at top; Tk class added in Task 3)
- Modify: `.gitignore` (add `.launcher.json`)
- Test: `tests/test_gui.py` (new)

**Interfaces:**
- Produces:
  - `build_command(python: str, camera: int, port: str, no_board: bool, calibrate: bool, config: str = "config.toml") -> list[str]` → `[python, "-u", "-m", "disk_sorter", "--stdin-commands", "--config", config, "--camera", str(camera)]` + `["--no-serial"]` if `no_board`, else `["--port", port]` if `port` + `["--calibrate"]` if `calibrate`.
  - `list_ports(pattern: str = "/dev/cu.usbmodem*") -> list[str]` — sorted glob.
  - `load_settings(path: Path) -> dict` / `save_settings(path: Path, d: dict) -> None` — keys `camera`, `port`, `no_board`, `calibrate`; missing or corrupt file → defaults `{"camera": cfg.camera.index, "port": "", "no_board": False, "calibrate": False}`.
  - `class SorterProcess` — `start(cmd: list[str], cwd)`, `send(ch: str)` (writes `ch + "\n"`, flushes; no-op if not running), `running -> bool`, `stop(timeout=3.0)` (send `q`, wait, then `terminate()`/`kill()`), `lines: queue.Queue[str]` filled by a reader thread over merged stdout/stderr.

- [ ] **Step 1: Write failing tests** in `tests/test_gui.py`:
  - `test_build_command_board` / `_no_board` / `_calibrate`: exact lists per the signature above; `--port` absent when `port == ""`.
  - `test_list_ports(tmp_path)`: create `cu.usbmodem2`, `cu.usbmodem1`, `cu.other` → returns the two usbmodem paths sorted.
  - `test_settings_roundtrip` and `test_settings_corrupt_file_gives_defaults`.
  - `test_sorter_process_echo`: start `[sys.executable, "-u", "-c", "import sys\nfor l in sys.stdin:\n print('got', l.strip(), flush=True)\n if l.strip()=='q': break"]`, `send("p")` → a line `"got p"` arrives within 2 s; `stop()` → `running is False`.
  - `test_sorter_process_stop_kills_stubborn`: child ignores stdin and sleeps 60 s; `stop(timeout=0.5)` returns with `running is False`.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_gui.py -v` — expect FAIL (import error).

- [ ] **Step 3: Implement** the helpers and `SorterProcess` (`subprocess.Popen(..., stdin=PIPE, stdout=PIPE, stderr=STDOUT, text=True, bufsize=1)`). `gui.py` must not import `tkinter` at module top-level of the helpers in a way that opens a display (import is fine; creating `Tk()` is not).

- [ ] **Step 4: Run** `.venv/bin/pytest -q` — all PASS.

- [ ] **Step 5: Commit** `feat: launcher process and settings helpers`.

### Task 3: Launcher window and double-click entry

**Files:**
- Modify: `src/disk_sorter/gui.py` (add `Launcher` Tk class and `main()`; `if __name__ == "__main__": main()`)
- Create: `Disk Sorter.command` (executable: `cd "$(dirname "$0")" && exec .venv/bin/python -m disk_sorter.gui`)
- Modify: `README.md` (short "Launcher" subsection under Running)

**Interfaces:**
- Consumes: everything from Task 2; `disk_sorter.config.load_config` for class names and default camera index.
- Produces: `main(argv=None)` — `--config` option (default `config.toml`).

- [ ] **Step 1: Build the window** per the spec sketch: camera `Spinbox`/`Combobox` 0–5 + "Preview cameras" (runs `python -m disk_sorter --list-cameras` in the background, then `open camera_*.jpg`); port `Combobox` from `list_ports()` + ↻ + "No board" checkbox; "Calibration overlay" checkbox; Start / Stop; one Teach button per configured class (`"1"`..), Teach-on-crossing (`"t"`), Undo (`"u"`), Clear (`"c"`, behind `messagebox.askyesno`), Overlay (`"k"`), Relearn belt (`"r"`), Colour report (`"p"`); scrolled read-only log. A 100 ms `after` loop drains `SorterProcess.lines` into the log and syncs button states with `running` (Review Focus: sorter exiting on its own). Save settings on Start. `WM_DELETE_WINDOW` → `stop()` then destroy.

- [ ] **Step 2: Smoke-test without hardware:** `.venv/bin/python -m disk_sorter.gui`, tick "No board", Start → OpenCV window opens and log shows `keys:`; press Colour report → separation report appears in the log; Relearn → `learning reset`; Stop → video window closes, Start re-enabled; `pgrep -f "disk_sorter --stdin"` prints nothing.

- [ ] **Step 3:** `chmod +x "Disk Sorter.command"`; double-click it in Finder → launcher opens.

- [ ] **Step 4: Run** `.venv/bin/pytest -q` — all PASS.

- [ ] **Step 5: Commit** `feat: launcher control window`.

### Task 4: Rig check (manual, with the user)

- [ ] Run once from the terminal and once from the launcher with the board attached; compare the fps on the overlay — expect the same within noise.
- [ ] Teach buttons, teach-on-crossing, and Stop/close behave like the keys; no leftover sorter process.
