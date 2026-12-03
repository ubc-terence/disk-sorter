"""Load config.toml into typed sections, falling back to defaults."""
from dataclasses import dataclass, field, fields
from pathlib import Path
import os
import re
import tomllib


@dataclass
class CameraConfig:
    index: int = 0
    width: int = 1280
    height: int = 720
    fps: int = 30
    lock_exposure: bool = True
    lock_white_balance: bool = True
    lock_focus: bool = True
    exposure: float | None = None
    wb_temperature: float | None = None
    focus: float | None = None


@dataclass
class DetectionConfig:
    radius: str = "auto"
    search_min_r: int = 8
    radius_tol: float = 0.25
    min_r: int = 20
    max_r: int = 80
    dp: float = 1.2
    min_dist: float = 40
    param1: float = 100
    param2: float = 30
    blur: int = 5
    channel: str = "gray"
    centre_frac: float = 0.5
    min_rim: float = 0.5
    region: list[int] = field(default_factory=list)   # [x0, y0, x1, y1] px; empty = all


@dataclass
class ClassificationConfig:
    classes: list[str] = field(default_factory=lambda: ["yellow", "purple", "blue"])
    l_weight: float = 0.5
    ab_weight: float = 1.0
    unknown_threshold: float = 20.0
    samples_file: str = "samples.json"


@dataclass
class TrackingConfig:
    direction: str | float = "auto"
    classify_mm: float = -30.0
    max_jump: float = 1.5
    max_missed_s: float = 1.0
    speed_window_s: float = 1.0
    disk_diameter_mm: float = 24.65
    learn_window: int = 15
    learn_min: int = 3


@dataclass
class GatesConfig:
    positions_mm: list[float] = field(default_factory=lambda: [40.0, 90.0])
    routes: dict[str, int] = field(default_factory=lambda: {"yellow": 1, "purple": 2})
    lead_s: float = 0.15
    latency_s: float = 0.08
    margin_mm: float = 5.0
    hold_mm: float = 5.0
    heartbeat_s: float = 0.2


@dataclass
class SerialConfig:
    port: str = ""
    baud: int = 115200


@dataclass
class Config:
    camera: CameraConfig = field(default_factory=CameraConfig)
    detection: DetectionConfig = field(default_factory=DetectionConfig)
    classification: ClassificationConfig = field(default_factory=ClassificationConfig)
    tracking: TrackingConfig = field(default_factory=TrackingConfig)
    gates: GatesConfig = field(default_factory=GatesConfig)
    serial: SerialConfig = field(default_factory=SerialConfig)


def _section(cls, values: dict, name: str):
    known = {f.name for f in fields(cls)}
    unknown = set(values) - known
    if unknown:
        raise ValueError(f"[{name}] unknown key(s): {', '.join(sorted(unknown))}")
    return cls(**values)


def gate_positions_error(pos: list[float], classify_mm: float) -> str | None:
    """Why these gate positions are invalid, or None if they are fine."""
    if not pos:
        return "[gates] positions_mm must list at least one gate"
    if any(b <= a for a, b in zip(pos, pos[1:])):
        return f"[gates] positions_mm must be strictly ascending (gate 1 first), got {pos}"
    if pos[0] <= classify_mm:
        return (f"[gates] positions_mm: gate 1 at {pos[0]} mm must be downstream "
                f"of the classify line ([tracking] classify_mm = {classify_mm})")
    return None


_SECTION = re.compile(r"^\s*\[([^\]]+)\]")
_POSITIONS = re.compile(r"^(\s*positions_mm\s*=\s*)\[[^\]]*\](.*)$")


def write_gate_positions(path: str | Path, pos: list[float]) -> None:
    """Rewrite only the [gates] positions_mm line of a TOML file, keeping its
    indentation, trailing comment and every other line. Adds the line (or the [gates]
    section, or the file) if missing. Raises ValueError, leaving the file untouched, if
    the result would not load with exactly these positions (a layout this simple
    rewrite doesn't handle, such as a multi-line array or an inline table)."""
    path = Path(path)
    value = "[" + ", ".join(f"{float(v):.1f}" for v in pos) + "]"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True) if path.exists() else []
    section, header = None, None
    for i, line in enumerate(lines):
        m = _SECTION.match(line)
        if m:
            section = m.group(1).strip()
            if section == "gates":
                header = i
            continue
        if section == "gates":
            m = _POSITIONS.match(line.rstrip("\r\n"))
            if m:
                end = line[len(line.rstrip("\r\n")):]
                lines[i] = f"{m.group(1)}{value}{m.group(2)}{end}"
                break
    else:
        new = f"positions_mm = {value}\n"
        if header is not None:
            lines.insert(header + 1, new)
        else:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
            lines += ["\n" if lines else "", "[gates]\n", new]
    text = "".join(lines)
    try:
        ok = tomllib.loads(text).get("gates", {}).get("positions_mm") == [float(v) for v in pos]
    except tomllib.TOMLDecodeError:
        ok = False
    if not ok:
        raise ValueError(f"could not rewrite [gates] positions_mm in {path}")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def load_config(path: str | Path | None = "config.toml") -> Config:
    """Read a TOML config. A missing file gives the defaults, with a warning."""
    if path is None:
        return Config()
    path = Path(path)
    if not path.exists():
        print(f"warning: {path} not found, using default settings")
        return Config()
    with path.open("rb") as f:
        data = tomllib.load(f)
    sections = {f.name: f.type for f in fields(Config)}
    unknown = set(data) - set(sections)
    if unknown:
        raise ValueError(f"{path}: unknown section(s): {', '.join(sorted(unknown))}")
    cfg = Config(**{name: _section(cls, data.get(name, {}), name)
                    for name, cls in sections.items()})
    d = cfg.tracking.direction
    if isinstance(d, str):
        if d not in ("auto", "down", "up", "left", "right"):
            raise ValueError("[tracking] direction must be auto, down, up, left, "
                             "right or an angle in degrees")
    elif isinstance(d, bool) or not -360 <= d <= 360:
        raise ValueError("[tracking] direction angle must be between -360 and 360 degrees")
    if cfg.detection.radius not in ("auto", "manual"):
        raise ValueError("[detection] radius must be auto or manual")
    pos = cfg.gates.positions_mm
    err = gate_positions_error(pos, cfg.tracking.classify_mm)
    if err:
        raise ValueError(err)
    if cfg.tracking.learn_min > cfg.tracking.learn_window:
        raise ValueError(f"[tracking] learn_min ({cfg.tracking.learn_min}) must not exceed "
                         f"learn_window ({cfg.tracking.learn_window})")
    for colour, gate in cfg.gates.routes.items():
        if colour not in cfg.classification.classes:
            raise ValueError(f"[gates] routes: {colour!r} is not in classification.classes")
        if isinstance(gate, bool) or not isinstance(gate, int):
            raise ValueError(f"[gates] routes: {colour} -> {gate!r} must be a gate number "
                             f"(1..{len(pos)})")
        if not 1 <= gate <= len(pos):
            raise ValueError(f"[gates] routes: {colour} -> gate {gate} but only "
                             f"{len(pos)} gate position(s) are set")
    if not 0.0 <= cfg.detection.min_rim <= 1.0:
        raise ValueError("[detection] min_rim must be between 0 and 1")
    g = cfg.detection.region
    if g != [] and not (isinstance(g, list) and len(g) == 4 and all(type(v) is int for v in g)
                        and 0 <= g[0] < g[2] and 0 <= g[1] < g[3]):
        raise ValueError("[detection] region must be [] or [x0, y0, x1, y1] in whole pixels, "
                         f"with x0 < x1 and y0 < y1, got {g!r}")
    if cfg.detection.channel not in ("gray", "chroma", "both"):
        raise ValueError("[detection] channel must be gray, chroma or both")
    return cfg
