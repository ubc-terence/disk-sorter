"""Launcher and control window: python -m disk_sorter.gui [--config config.toml]

Starts the sorter as a subprocess (its OpenCV video window and timing are unchanged),
sends it the same commands as the keys, and shows its console output.
"""
import glob
import json
import queue
import subprocess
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


def list_ports(pattern: str = "/dev/cu.usbmodem*") -> list[str]:
    return sorted(glob.glob(pattern))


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
