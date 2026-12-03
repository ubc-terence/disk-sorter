"""Launcher and control window: python -m disk_sorter.gui [--config config.toml]

Starts the sorter as a subprocess (its OpenCV video window and timing are unchanged),
sends it the same commands as the keys, and shows its console output.
"""
import glob
import json
import os
import queue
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


MAX_LOG_LINES = 2000          # a long rig run prints thousands of lines
_PROBLEMS = ("stall at", "warning", "conflict at", "board: err", "board: watchdog",
             "could not", "camera returned no frame", "traceback", "error")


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
        cmd = build_command(self.python, s["camera"], s["port"], s["no_board"],
                            s["calibrate"], self.config_path)
        self.append("$ " + " ".join(cmd[1:]))
        try:
            self.proc.start(cmd, cwd=self.cwd)
        except OSError as e:
            self.append(f"could not start the sorter: {e}")
        self.sync()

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
                self.append(self.proc.lines.get_nowait())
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
