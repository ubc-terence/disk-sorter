"""Load config.toml into typed sections, falling back to defaults."""
from dataclasses import dataclass, field, fields
from pathlib import Path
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
    min_r: int = 20
    max_r: int = 80
    dp: float = 1.2
    min_dist: float = 40
    param1: float = 100
    param2: float = 30
    blur: int = 5
    channel: str = "gray"
    centre_frac: float = 0.5


@dataclass
class ClassificationConfig:
    classes: list[str] = field(default_factory=lambda: ["yellow", "purple", "blue"])
    l_weight: float = 0.5
    ab_weight: float = 1.0
    unknown_threshold: float = 20.0
    samples_file: str = "samples.json"


@dataclass
class TrackingConfig:
    direction: str = "down"
    trigger_line: float = 0.6
    max_jump_px: float = 80
    max_missed: int = 5
    disk_diameter_mm: float = 24.3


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
    serial: SerialConfig = field(default_factory=SerialConfig)


def _section(cls, values: dict, name: str):
    known = {f.name for f in fields(cls)}
    unknown = set(values) - known
    if unknown:
        raise ValueError(f"[{name}] unknown key(s): {', '.join(sorted(unknown))}")
    return cls(**values)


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
    if cfg.tracking.direction not in ("down", "up", "left", "right"):
        raise ValueError("[tracking] direction must be down, up, left or right")
    if cfg.detection.channel not in ("gray", "chroma"):
        raise ValueError("[detection] channel must be gray or chroma")
    return cfg
