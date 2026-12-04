"""Launcher and control window: python -m disk_sorter.gui [--config config.toml]

Starts the sorter as a subprocess (its OpenCV video window and timing are unchanged),
sends it the same commands as the keys, and shows its console output.
"""
import glob
import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
from pathlib import Path

SETTINGS_FILE = ".launcher.json"


def build_command(python: str, camera: int, port: str, no_board: bool, calibrate: bool,
                  config: str = "config.toml") -> list[str]:
    cmd = [python, "-u", "-m", "disk_sorter", "--stdin-commands", "--config", config,
           "--camera", str(camera)]
    if no_board:
        cmd.append("--no-serial")
    elif port:
        cmd += ["--port", port]
    if calibrate:
        cmd.append("--calibrate")
    return cmd


ESPRESSIF_VID = 0x303A      # USB vendor of the ESP32-C3's built-in USB port


def list_ports() -> list[str]:
    """USB serial ports (COM5, /dev/cu.usbmodem1, ...), Espressif boards first; none if
    pyserial is missing."""
    try:
        from serial.tools.list_ports import comports
    except ImportError:
        return []
    usb = [p for p in comports() if p.vid is not None]
    return [p.device for p in sorted(usb, key=lambda p: (p.vid != ESPRESSIF_VID, p.device))]


def open_files(paths: list[str], platform: str = sys.platform) -> None:
    """Open files in the system's default viewer."""
    if platform == "win32":
        for p in paths:
            os.startfile(p)
    else:
        subprocess.run(["open" if platform == "darwin" else "xdg-open", *paths])


def pick_port(current: str, ports: list[str]) -> str:
    """Keep the current port if it is still plugged in; otherwise take the first one
    found. With nothing found, keep whatever was typed or saved."""
    if not ports or current in ports:
        return current
    return ports[0]


def servo_line(gate: int, rest: int, divert_angle: int, divert: bool) -> str:
    """The sorter command that sets a gate's angles and shows one of them
    (the divert angle if divert, else the rest angle)."""
    return f"servo {gate} {rest} {divert_angle} {'divert' if divert else 'rest'}"


def parse_angle(text: str) -> int | None:
    """A whole angle 0..180 from a box, or None."""
    text = text.strip()
    if not text.isdigit():
        return None
    v = int(text)
    return v if v <= 180 else None


def gate_line(gate: int, mm: float, in_s: float | None = None,
              out_s: float | None = None) -> str:
    """The sorter command that puts a gate at mm (and sets its arm times, if given)."""
    times = f" {in_s:g} {out_s:g}" if in_s is not None and out_s is not None else ""
    return f"gate {gate} {mm:.1f}{times}"


def parse_mm(text: str) -> float | None:
    """A finite distance in mm from a box, or None."""
    try:
        v = float(text.strip())
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def gate_set_message(text: str) -> bool:
    """True for the sorter's line saying a gate position was saved."""
    return re.match(r"gate \d+ set to ", text) is not None


def set_gate_in_file(config_path: str, gate: int, mm: float, in_s: float | None = None,
                     out_s: float | None = None) -> str:
    """With the sorter stopped: put gate `gate` at mm (and set its arm times, if given)
    in config_path, checked as the sorter would. Returns the message to log."""
    from .config import load_config, save_gate_position
    try:
        cfg = load_config(config_path)
    except (OSError, ValueError) as e:
        return f"set gate: could not read {config_path}: {e}"
    return save_gate_position(cfg, gate, round(mm, 1), config_path, in_s, out_s)


def save_lines(boxes: list[tuple[str, str]]) -> list[str] | None:
    """Commands that send every gate's (rest, divert) box values, then save them; None
    if a box doesn't hold a whole angle 0..180. Sent first because a box only sends
    its value on an arrow click or Return."""
    lines = []
    for g, (rest, divert) in enumerate(boxes, 1):
        r, d = parse_angle(rest), parse_angle(divert)
        if r is None or d is None:
            return None
        lines.append(f"servo {g} {r} {d}")
    return lines + ["servo save"]


MAX_LOG_LINES = 2000          # a long rig run prints thousands of lines
_PROBLEMS = ("stall at", "warning", "conflict at", "board: err", "board: watchdog",
             "could not", "camera returned no frame", "traceback", "error",
             "not saved", "servo: need", "servo: expected", "angles must be")


def line_tag(text: str) -> str | None:
    """"problem" for a sorter line worth noticing (a stall, a warning, a gate conflict,
    a board error, a refused set-gate), else None."""
    low = text.lower()
    refused = (low.startswith("set gate: ")
               and not low.startswith(("set gate: press", "set gate: cancelled")))
    return "problem" if refused or any(p in low for p in _PROBLEMS) else None


def lines_to_drop(n_lines: int, keep: int = MAX_LOG_LINES) -> int:
    """How many of the oldest log lines to remove to keep at most `keep`."""
    return max(0, n_lines - keep)


def _defaults(default_camera: int) -> dict:
    return {"camera": default_camera, "port": "", "no_board": False, "calibrate": False}


def load_settings(path: Path, default_camera: int = 0) -> dict:
    """Last launcher choices; defaults for a missing, corrupt or mistyped file."""
    d = _defaults(default_camera)
    try:
        saved = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return d
    if not isinstance(saved, dict):
        return d
    types = {"camera": int, "port": str, "no_board": bool, "calibrate": bool}
    if any(k in saved and (type(saved[k]) is not t) for k, t in types.items()):
        return d
    d.update({k: saved[k] for k in types if k in saved})
    return d


def save_settings(path: Path, d: dict) -> None:
    try:
        Path(path).write_text(json.dumps(d, indent=2) + "\n")
    except OSError:
        pass


class SorterProcess:
    """The sorter subprocess: commands go to its stdin, merged stdout/stderr lines
    arrive on `lines`."""

    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.lines: queue.Queue[str] = queue.Queue()

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, cmd: list[str], cwd) -> None:
        self.proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, bufsize=1)
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()

    def _read(self, proc):
        for line in proc.stdout:
            self.lines.put(line.rstrip("\n"))

    def send(self, ch: str) -> None:
        if not self.running:
            return
        try:
            self.proc.stdin.write(ch + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            pass

    def stop(self, timeout: float = 3.0) -> None:
        """Ask the sorter to quit (q); terminate, then kill, if it doesn't."""
        proc = self.proc
        if proc is None:
            return
        self.send("q")
        for signal_ in (None, proc.terminate, proc.kill):
            if signal_:
                signal_()
            try:
                proc.wait(timeout=timeout)
                break
            except subprocess.TimeoutExpired:
                continue
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass


class Launcher:
    """The Tk window. Pure helpers above; nothing here runs at import."""

    def __init__(self, root, config_path: str = "config.toml"):
        import tkinter as tk
        from tkinter import ttk, scrolledtext

        from .config import load_config

        self.tk, self.root = tk, root
        self.config_path = config_path
        self.cwd = Path.cwd()
        self.python = sys.executable
        cfg = load_config(config_path)
        self.classes = list(cfg.classification.classes)
        self.n_gates = len(cfg.gates.positions_mm)
        self.angle_vars: list[tuple] = []      # (rest, divert) StringVars per gate
        self.gate_vars = []                    # (distance mm, in s, out s) per gate
        self.settings_path = self.cwd / SETTINGS_FILE
        s = load_settings(self.settings_path, default_camera=cfg.camera.index)
        self.proc = SorterProcess()
        self.was_running = False
        self.previewing = False

        root.title("Disk Sorter")
        root.minsize(560, 420)
        pad = {"padx": 6, "pady": 4}

        setup = ttk.LabelFrame(root, text="Setup")
        setup.pack(fill="x", **pad)
        ttk.Label(setup, text="Camera").grid(row=0, column=0, sticky="w", **pad)
        self.camera = tk.StringVar(value=str(s["camera"]))
        ttk.Combobox(setup, textvariable=self.camera, values=[str(i) for i in range(6)],
                     width=4, state="readonly").grid(row=0, column=1, sticky="w", **pad)
        self.preview_btn = ttk.Button(setup, text="Preview cameras", command=self.preview)
        self.preview_btn.grid(row=0, column=2, sticky="w", **pad)

        ttk.Label(setup, text="Board").grid(row=1, column=0, sticky="w", **pad)
        self.port = tk.StringVar(value=s["port"])
        self.port_box = ttk.Combobox(setup, textvariable=self.port, width=28)
        self.port_box.grid(row=1, column=1, columnspan=2, sticky="we", **pad)
        ttk.Button(setup, text="↻", width=3, command=self.refresh_ports).grid(
            row=1, column=3, **pad)
        self.no_board = tk.BooleanVar(value=s["no_board"])
        ttk.Checkbutton(setup, text="No board", variable=self.no_board).grid(
            row=1, column=4, sticky="w", **pad)

        self.calibrate = tk.BooleanVar(value=s["calibrate"])
        ttk.Checkbutton(setup, text="Calibration overlay", variable=self.calibrate).grid(
            row=2, column=0, columnspan=2, sticky="w", **pad)
        self.start_btn = ttk.Button(setup, text="Start", command=self.start)
        self.start_btn.grid(row=2, column=3, **pad)
        self.stop_btn = ttk.Button(setup, text="Stop", command=self.stop)
        self.stop_btn.grid(row=2, column=4, **pad)

        ctl = ttk.LabelFrame(root, text="Controls")
        ctl.pack(fill="x", **pad)
        self.cmd_buttons = []

        def button(row, text, cmd, col):
            b = ttk.Button(ctl, text=text, command=cmd)
            b.grid(row=row, column=col, sticky="we", **pad)
            self.cmd_buttons.append(b)

        ttk.Label(ctl, text="Teach now").grid(row=0, column=0, sticky="w", **pad)
        for i, c in enumerate(self.classes[:9], 1):
            button(0, c.capitalize(), lambda k=str(i): self.proc.send(k), i)
        ttk.Label(ctl, text="Teach").grid(row=1, column=0, sticky="w", **pad)
        button(1, "On crossing (cycle)", lambda: self.proc.send("t"), 1)
        button(1, "Undo", lambda: self.proc.send("u"), 2)
        button(1, "Clear…", self.clear, 3)
        ttk.Label(ctl, text="Belt").grid(row=2, column=0, sticky="w", **pad)
        button(2, "Overlay on/off", lambda: self.proc.send("k"), 1)
        button(2, "Relearn belt", lambda: self.proc.send("r"), 2)
        button(2, "Colour report", lambda: self.proc.send("p"), 3)
        ttk.Label(ctl, text="Gates").grid(row=3, column=0, sticky="w", **pad)
        for g in range(1, min(self.n_gates, 9) + 1):
            button(3, f"Set gate {g} here", lambda g=g: self.proc.send(f"g{g}"), g)

        dist = ttk.LabelFrame(root, text="Gates (distance: mm from the image centre, "
                                         "downstream; arm in/out: seconds; works with the "
                                         "sorter stopped too)")
        dist.pack(fill="x", **pad)
        heads = ("", "distance mm", "in s (before the disk)", "out s (after it)", "")
        for col, text in enumerate(heads):
            ttk.Label(dist, text=text).grid(row=0, column=col, sticky="w", **pad)
        for g in range(1, self.n_gates + 1):
            row = []
            ttk.Label(dist, text=f"Gate {g}").grid(row=g, column=0, sticky="w", **pad)
            for col, (value, lo, hi, step) in enumerate((
                    (cfg.gates.positions_mm[g - 1], -500, 500, 0.5),
                    (cfg.gates.in_s[g - 1], 0, 2, 0.01),
                    (cfg.gates.out_s[g - 1], 0, 2, 0.01)), 1):
                var = tk.StringVar(value=f"{value:g}")
                row.append(var)
                box = ttk.Spinbox(dist, from_=lo, to=hi, increment=step, width=7,
                                  textvariable=var)
                box.grid(row=g, column=col, sticky="w", **pad)
                for event in ("<Return>", "<KP_Enter>"):
                    box.bind(event, lambda e, g=g: self.set_gate_distance(g))
            ttk.Button(dist, text="Set", width=4,
                       command=lambda g=g: self.set_gate_distance(g)).grid(
                row=g, column=4, sticky="w", **pad)
            self.gate_vars.append(tuple(row))

        srv = ttk.LabelFrame(root, text="Servos (degrees; each button shows that "
                                        "position for 5 s)")
        srv.pack(fill="x", **pad)
        for g in range(1, self.n_gates + 1):
            rest = tk.StringVar(value=str(cfg.gates.rest_deg[g - 1]))
            divert = tk.StringVar(value=str(cfg.gates.divert_deg[g - 1]))
            self.angle_vars.append((rest, divert))
            ttk.Label(srv, text=f"Gate {g}").grid(row=g, column=0, sticky="w", **pad)
            for col, (text, var, to_divert) in enumerate(
                    (("Start", rest, False), ("End", divert, True))):
                b = ttk.Button(srv, text=text,
                               command=lambda g=g, d=to_divert: self.show_servo(g, d))
                b.grid(row=g, column=1 + 2 * col, sticky="we", **pad)
                box = ttk.Spinbox(srv, from_=0, to=180, increment=1, width=5,
                                  textvariable=var,
                                  command=lambda g=g, d=to_divert: self.show_servo(g, d))
                box.grid(row=g, column=2 + 2 * col, sticky="w", **pad)
                for event in ("<Return>", "<KP_Enter>"):
                    box.bind(event, lambda e, g=g, d=to_divert: self.show_servo(g, d))
                self.cmd_buttons += [b, box]
        save = ttk.Button(srv, text="Save angles", command=self.save_angles)
        save.grid(row=self.n_gates, column=5, sticky="we", **pad)
        self.cmd_buttons.append(save)

        self.log = scrolledtext.ScrolledText(root, height=14, state="disabled",
                                             font="TkFixedFont")
        self.log.tag_configure("problem", foreground="#c0392b")
        self.log.pack(fill="both", expand=True, **pad)

        self.refresh_ports()
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.sync()
        root.after(100, self.tick)

    # --- actions -------------------------------------------------------------------
    def append(self, text: str):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n", line_tag(text) or ())
        drop = lines_to_drop(int(self.log.index("end-1c").split(".")[0]) - 1)
        if drop:
            self.log.delete("1.0", f"{drop + 1}.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def refresh_ports(self):
        ports = list_ports()
        self.port_box["values"] = ports
        current, chosen = self.port.get().strip(), pick_port(self.port.get().strip(), ports)
        if chosen != current:
            if current:
                self.append(f"board {current} not found; using {chosen}")
            self.port.set(chosen)

    def settings(self) -> dict:
        return {"camera": int(self.camera.get()), "port": self.port.get().strip(),
                "no_board": bool(self.no_board.get()), "calibrate": bool(self.calibrate.get())}

    def start(self):
        if self.proc.running:
            return
        s = self.settings()
        save_settings(self.settings_path, s)
        self.reload_angles()
        cmd = build_command(self.python, s["camera"], s["port"], s["no_board"],
                            s["calibrate"], self.config_path)
        self.append("$ " + " ".join(cmd[1:]))
        try:
            self.proc.start(cmd, cwd=self.cwd)
        except OSError as e:
            self.append(f"could not start the sorter: {e}")
        self.sync()

    def show_servo(self, gate: int, divert: bool):
        """Send gate `gate`'s angles from its boxes and show one position."""
        rest_var, divert_var = self.angle_vars[gate - 1]
        rest, div = parse_angle(rest_var.get()), parse_angle(divert_var.get())
        if rest is None or div is None:
            self.append(f"gate {gate}: angles must be whole degrees 0-180")
            return
        self.proc.send(servo_line(gate, rest, div, divert))

    def set_gate_distance(self, gate: int):
        """Put a gate at the typed distance with the typed arm times: through the sorter
        if it runs (it applies and saves them), else straight into the config file."""
        mm, in_s, out_s = (parse_mm(v.get()) for v in self.gate_vars[gate - 1])
        if mm is None or in_s is None or out_s is None:
            self.append(f"set gate: gate {gate} needs a distance in mm and in/out times "
                        "in seconds")
            return
        if self.proc.running:
            self.proc.send(gate_line(gate, mm, in_s, out_s))
        else:
            self.append(set_gate_in_file(self.config_path, gate, mm, in_s, out_s))
            self.reload_gates()

    def reload_gates(self):
        """Show the saved gate distances and times (after a set-gate, or a refused one)."""
        from .config import load_config
        try:
            g = load_config(self.config_path).gates
        except (OSError, ValueError):
            return
        for vars_, values in zip(self.gate_vars, zip(g.positions_mm, g.in_s, g.out_s)):
            for var, v in zip(vars_, values):
                var.set(f"{v:g}")

    def save_angles(self):
        lines = save_lines([(r.get(), d.get()) for r, d in self.angle_vars])
        if lines is None:
            self.append("not saved: every angle must be a whole number of degrees 0-180")
            return
        for line in lines:
            self.proc.send(line)

    def reload_angles(self):
        """Show the saved angles: they are what the sorter sends to the board at start."""
        from .config import load_config
        try:
            gates = load_config(self.config_path).gates
        except (OSError, ValueError) as e:
            self.append(f"could not read the servo angles: {e}")
            return
        for (rest, divert), r, d in zip(self.angle_vars, gates.rest_deg, gates.divert_deg):
            rest.set(str(r))
            divert.set(str(d))

    def stop(self):
        if self.proc.running:
            self.append("stopping…")
            threading.Thread(target=self.proc.stop, daemon=True).start()

    def clear(self):
        from tkinter import messagebox
        if messagebox.askyesno("Clear samples", "Delete all taught colour samples?",
                               parent=self.root):
            self.proc.send("c")

    def preview(self):
        import time
        self.append("saving a snapshot from each camera…")
        self.previewing = True
        self.sync()
        started = time.time()

        def work():
            # Runs off the Tk thread: report through the log queue and a flag only.
            try:
                r = subprocess.run([self.python, "-m", "disk_sorter", "--list-cameras"],
                                   cwd=self.cwd, capture_output=True, text=True)
                out = (r.stdout + r.stderr).strip()
                shots = sorted(f for f in glob.glob(str(self.cwd / "camera_*.jpg"))
                               if Path(f).stat().st_mtime >= started - 1)
                if shots:
                    open_files(shots)
                self.proc.lines.put(out or "no cameras found")
            except OSError as e:
                self.proc.lines.put(f"camera preview failed: {e}")
            finally:
                self.previewing = False

        threading.Thread(target=work, daemon=True).start()

    def close(self):
        if self.proc.running:
            self.proc.stop()
        self.root.destroy()

    # --- polling -------------------------------------------------------------------
    def sync(self):
        running = self.proc.running
        on, off = ["!disabled"], ["disabled"]
        for b in self.cmd_buttons + [self.stop_btn]:
            b.state(on if running else off)
        self.start_btn.state(off if running or self.previewing else on)
        self.preview_btn.state(off if running or self.previewing else on)
        if self.was_running and not running:
            self.append(f"sorter stopped (exit code {self.proc.proc.returncode})")
        self.was_running = running

    def tick(self):
        try:
            while True:
                line = self.proc.lines.get_nowait()
                self.append(line)
                if gate_set_message(line) or line.startswith("set gate: "):
                    self.reload_gates()
        except queue.Empty:
            pass
        self.sync()
        self.root.after(100, self.tick)


def main(argv=None):
    import argparse
    import tkinter as tk

    p = argparse.ArgumentParser(prog="disk_sorter.gui", description=__doc__)
    p.add_argument("--config", default="config.toml", help="TOML settings file")
    args = p.parse_args(argv)
    root = tk.Tk()
    Launcher(root, args.config)
    root.mainloop()


if __name__ == "__main__":
    main()
