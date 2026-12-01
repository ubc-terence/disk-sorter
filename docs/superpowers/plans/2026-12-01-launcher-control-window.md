# Launcher and Control Window Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Tkinter window that starts the sorter as a subprocess, sends it key-equivalent commands, and shows its output, without changing the sorter's loop timing.

**Architecture:** The sorter gains `--port` and `--stdin-commands`; its key handling moves into one `handle_command` used by both `cv2.waitKey` and a stdin queue. A separate process, `disk_sorter.gui`, builds the command line, runs `python -u -m disk_sorter ...`, writes command lines to its stdin and pipes stdout/stderr into a log pane.

**Tech Stack:** Python 3.11, Tkinter 8.6 (stdlib), OpenCV, pytest.

**Spec:** `docs/superpowers/specs/2026-12-01-launcher-control-window-design.md`

## Global Constraints

- No new dependencies (Tkinter is stdlib; it works in `.venv`, Tk 8.6).
- Without `--stdin-commands`, the sorter behaves exactly as today; every key keeps its current behaviour.
- The launcher never writes `config.toml`; overrides go via CLI flags. The sorter rewrites only the `[gates] positions_mm` line, and only on a successful set-gate.
- Launcher state file: `.launcher.json` at the repo root, git-ignored.
- Stop: send `q`, wait ~3 s, then terminate. Closing the launcher stops the sorter.
- Pure logic in `gui.py` must be importable and testable without opening a Tk window.

## Review Focus

- Sorter exits on its own (camera fails, `q` pressed in the video window) → launcher notices, re-enables Start, disables command buttons.
- stdin closes (launcher killed) → sorter's reader thread ends quietly; sorter keeps running and is still quittable with `q` in the video window.
- Unknown or blank stdin line → ignored, no crash.
- A teach digit beyond the configured class count (e.g. `4` with 3 classes) → ignored, same as the key today.
- Board unplugged / no `/dev/cu.usbmodem*` → port list empty; Start with no port and "No board" unchecked still runs (sorter warns and continues, as today).
- Set-gate while a second disk (or a stray circle) is in view → refused with "need exactly one disk in view (found N)"; config untouched.

---

### Task 1: Sorter — `handle_command`, `--stdin-commands`, `--port`

**Files:**
- Modify: `src/disk_sorter/app.py` (move key branch of `run()` into `handle_command`; add stdin queue)
- Modify: `src/disk_sorter/__main__.py`
- Test: `tests/test_commands.py` (new)

**Interfaces:**
- Produces:
  - `app.handle_command(ch: str, sorter: Sorter, state: dict, save: Callable[[], None]) -> bool` — returns `True` to quit. `state` holds `"calibrate": bool`; `teach_cycle` derived from `sorter.cfg.classification.classes`. Commands: `"q"`, `"1"`..`"9"`, `"t"`, `"u"`, `"c"`, `"k"`, `"r"`, `"p"`; anything else → `False`, no effect.
  - `app.start_stdin_reader(stream=sys.stdin) -> queue.Queue[str]` — daemon thread puts each stripped non-empty line on the queue; ends silently at EOF. `run()` feeds each line through `handle_command` one character at a time.
  - `app.run(cfg, calibrate=False, use_serial=True, stdin_commands=False)`.
  - `app.run(..., config_path: str = "config.toml")` — `__main__` passes `args.config`; used by Task 2.
  - CLI: `--port PATH` sets `cfg.serial.port`; `--stdin-commands` passes through to `run`.

- [ ] **Step 1: Write failing tests** in `tests/test_commands.py`, building a real `Sorter(Config(), Classifier(...), out)` with a stub `out` (`set_gates`, `poll`, `connected`) as `tests/test_sorter.py` does:
  - `test_quit`: `handle_command("q", ...) is True`.
  - `test_teach_cycle`: `"t"` four times → `sorter.teach_label` goes `"yellow"`, `"purple"`, `"blue"`, `None`.
  - `test_overlay_toggle`: `state={"calibrate": False}`, `"k"` → `state["calibrate"] is True`.
  - `test_reset_learning_called`: monkeypatch `sorter.reset_learning` to record a call; `"r"` → called once.
  - `test_unknown_and_out_of_range_ignored`: `"x"`, `"4"`, `""` each return `False` and leave `clf.counts()` unchanged.
  - `test_clear_saves`: after teaching one sample, `"c"` → counts all zero and `save` called.
  - `test_stdin_reader`: `start_stdin_reader(io.StringIO("1\n\ng1\n"))` → queue yields `"1"`, `"g1"` (use `get(timeout=1)`), then is empty.
  - `test_port_flag`: monkeypatch `disk_sorter.__main__.run` to capture `cfg`; `main(["--port", "/dev/cu.x", "--stdin-commands"])` → `cfg.serial.port == "/dev/cu.x"` and `stdin_commands=True` passed.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_commands.py -v` — expect FAIL (`handle_command` not defined).

- [ ] **Step 3: Implement.** In `run()`, replace the `if key == ...` chain with `ch = chr(key) if key != 255 else ""`, then `if handle_command(ch, ...) : break`; when `stdin_commands`, also drain the queue each frame with `get_nowait()` and stop on `True`. Messages printed stay identical. `calibrate` is read from `state["calibrate"]`.

- [ ] **Step 4: Run** `.venv/bin/pytest -q` — expect all tests (existing 88 + new) PASS.

- [ ] **Step 5: Commit** `feat: stdin commands and --port for the sorter`.

### Task 2: Sorter — set gate position from a held disk

**Files:**
- Modify: `src/disk_sorter/config.py` (extract checker; add line rewriter)
- Modify: `src/disk_sorter/app.py` (`g` + digit in `handle_command`; status line)
- Test: `tests/test_set_gate.py` (new)

**Interfaces:**
- Consumes: `handle_command`, `state`, `run(config_path=...)` from Task 1.
- Produces:
  - `config.gate_positions_error(pos: list[float], classify_mm: float) -> str | None` — the empty / strictly-ascending / gate-1-downstream-of-classify messages now in `load_config`; `load_config` raises `ValueError(msg)` when it returns one (existing messages unchanged).
  - `config.write_gate_positions(path: str | Path, pos: list[float]) -> None` — replaces only the `positions_mm = [...]` line inside `[gates]`, keeping indentation and trailing `# comment`; inserts the line right after `[gates]` if missing; appends a `[gates]` section if missing; creates the file if absent. Values written like `[40.0, 92.5]`.
  - `app.set_gate(sorter: Sorter, gate: int, config_path: str) -> str` — returns the message to print. On success: sets `sorter.cfg.gates.positions_mm[gate-1]`, writes the file, returns `"gate {g} set to {s} mm (saved to {path})"`.
  - `handle_command`: `"g"` sets `state["pending_gate"] = True`; while pending, a digit `1..len(positions_mm)` calls `set_gate` and prints its message; any other character clears pending and is otherwise ignored. `status_lines` gets `"SET GATE: press 1-N"` when pending (pass via `state`).

- [ ] **Step 1: Write failing tests** in `tests/test_set_gate.py`. Use a locked sorter built by running `belt_frames` from `conftest` through `Sorter.process` (as `tests/test_sorter.py` does), then one `make_frame([(x, y, "yellow")])` frame so `sorter.detections` holds one disk:
  - `test_sets_gate_and_writes_file`: copy a config with comments to `tmp_path`; `set_gate(sorter, 2, path)` → `positions_mm[1]` equals `round(belt.s_mm(x, y) * 2) / 2`; the file's `positions_mm` line has the new value and its original trailing comment; every other line byte-identical; `load_config(path)` succeeds.
  - `test_refuses_when_not_locked`: fresh sorter → message contains `"not locked"`; file unchanged.
  - `test_refuses_zero_or_two_disks`: message contains `"exactly one disk"` and the count.
  - `test_refuses_out_of_order`: disk upstream of gate 1 set as gate 2 → message contains `"ascending"`; positions unchanged.
  - `test_refuses_upstream_of_classify_line`: gate 1 at a disk upstream of `classify_mm` → message contains `"classify"`.
  - `test_write_gate_positions_missing_line` and `_missing_section`: result loads with `load_config` and has the given positions.
  - `test_g_then_digit_via_handle_command`: `"g"` then `"2"` calls `set_gate` (monkeypatch to record); `"g"` then `"x"` clears pending; `"g"` then `"1"` does **not** teach a sample.
  - `test_load_config_messages_unchanged`: existing `ValueError` text for a descending list still matches.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_set_gate.py -v` — expect FAIL.

- [ ] **Step 3: Implement** per the Interfaces block. Refusal messages: `"set gate: belt not locked yet"`, `"set gate: need exactly one disk in view (found N)"`, and the checker's message prefixed with `"set gate: "`. Line rewrite: regex over the lines between `[gates]` and the next `[section]` header; no TOML writer dependency.

- [ ] **Step 4: Run** `.venv/bin/pytest -q` — all PASS.

- [ ] **Step 5: Commit** `feat: set gate positions from a disk held at the pivot`.

### Task 3: Launcher logic (no window)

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

### Task 4: Launcher window and double-click entry

**Files:**
- Modify: `src/disk_sorter/gui.py` (add `Launcher` Tk class and `main()`; `if __name__ == "__main__": main()`)
- Create: `Disk Sorter.command` (executable: `cd "$(dirname "$0")" && exec .venv/bin/python -m disk_sorter.gui`)
- Modify: `README.md` (short "Launcher" subsection under Running)

**Interfaces:**
- Consumes: everything from Task 3; `g<n>` commands from Task 2; `disk_sorter.config.load_config` for class names and default camera index.
- Produces: `main(argv=None)` — `--config` option (default `config.toml`).

- [ ] **Step 1: Build the window** per the spec sketch: camera `Spinbox`/`Combobox` 0–5 + "Preview cameras" (runs `python -m disk_sorter --list-cameras` in the background, then `open camera_*.jpg`); port `Combobox` from `list_ports()` + ↻ + "No board" checkbox; "Calibration overlay" checkbox; Start / Stop; one Teach button per configured class (`"1"`..), Teach-on-crossing (`"t"`), Undo (`"u"`), Clear (`"c"`, behind `messagebox.askyesno`), Overlay (`"k"`), Relearn belt (`"r"`), Colour report (`"p"`); one **Set gate N here** button per configured gate (sends `"g{N}"`); scrolled read-only log. A 100 ms `after` loop drains `SorterProcess.lines` into the log and syncs button states with `running` (Review Focus: sorter exiting on its own). Save settings on Start. `WM_DELETE_WINDOW` → `stop()` then destroy.

- [ ] **Step 2: Smoke-test without hardware:** `.venv/bin/python -m disk_sorter.gui`, tick "No board", Start → OpenCV window opens and log shows `keys:`; press Colour report → separation report appears in the log; Relearn → `learning reset`; Set gate 1 here with no belt locked → log shows `set gate: belt not locked yet`; Stop → video window closes, Start re-enabled; `pgrep -f "disk_sorter --stdin"` prints nothing.

- [ ] **Step 3:** `chmod +x "Disk Sorter.command"`; double-click it in Finder → launcher opens.

- [ ] **Step 4: Run** `.venv/bin/pytest -q` — all PASS.

- [ ] **Step 5: Commit** `feat: launcher control window`.

### Task 5: Rig check (manual, with the user)

- [ ] Run once from the terminal and once from the launcher with the board attached; compare the fps on the overlay — expect the same within noise.
- [ ] Teach buttons, teach-on-crossing, and Stop/close behave like the keys; no leftover sorter process.
- [ ] Hold a disk at each gate pivot, click Set gate 1 / 2 here; the gate line on the overlay moves to the disk, and `config.toml` shows the new values with comments intact.
