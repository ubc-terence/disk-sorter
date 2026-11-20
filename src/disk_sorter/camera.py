"""Open the webcam and lock exposure, white balance and focus where the driver allows."""
import sys

import cv2

from .config import CameraConfig


def _try_set(cap, prop, value, name, warnings):
    """Set a property and read it back; record a warning if it didn't stick."""
    ok = cap.set(prop, value)
    got = cap.get(prop)
    if not ok or abs(got - value) > max(1e-3, abs(value) * 0.05):
        warnings.append(f"could not set {name} to {value} (driver reports {got:g})")
        return False
    return True


def lock_controls(cap, cfg: CameraConfig):
    """Apply the manual-control settings; returns a list of warning strings."""
    warnings = []
    if cfg.lock_exposure:
        # "Manual" is 1 on V4L2 and 0.25 on most other backends.
        manual = 1 if sys.platform.startswith("linux") else 0.25
        _try_set(cap, cv2.CAP_PROP_AUTO_EXPOSURE, manual, "auto exposure off", warnings)
        if cfg.exposure is not None:
            _try_set(cap, cv2.CAP_PROP_EXPOSURE, cfg.exposure, "exposure", warnings)
    if cfg.lock_white_balance:
        _try_set(cap, cv2.CAP_PROP_AUTO_WB, 0, "auto white balance off", warnings)
        if cfg.wb_temperature is not None:
            _try_set(cap, cv2.CAP_PROP_WB_TEMPERATURE, cfg.wb_temperature,
                     "white balance temperature", warnings)
    if cfg.lock_focus:
        _try_set(cap, cv2.CAP_PROP_AUTOFOCUS, 0, "autofocus off", warnings)
        if cfg.focus is not None:
            _try_set(cap, cv2.CAP_PROP_FOCUS, cfg.focus, "focus", warnings)
    return warnings


def _backend():
    return cv2.CAP_AVFOUNDATION if sys.platform == "darwin" else cv2.CAP_ANY


def list_cameras(max_index=5):
    """Grab one frame from each index and save camera_<i>.jpg to tell them apart."""
    found = []
    for i in range(max_index):
        cap = cv2.VideoCapture(i, _backend())
        ok, frame = cap.read() if cap.isOpened() else (False, None)
        cap.release()
        if ok:
            cv2.imwrite(f"camera_{i}.jpg", frame)
            print(f"camera {i}: {frame.shape[1]}x{frame.shape[0]} -> camera_{i}.jpg")
            found.append(i)
    if not found:
        print("no cameras could be opened (on macOS, check camera permission for your terminal)")
    return found


def open_camera(cfg: CameraConfig):
    backend = _backend()
    cap = cv2.VideoCapture(cfg.index, backend)
    if not cap.isOpened():
        hint = (" On macOS, allow camera access for your terminal in System Settings >"
                " Privacy & Security > Camera.") if sys.platform == "darwin" else ""
        raise RuntimeError(f"could not open camera {cfg.index}.{hint}")
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg.width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg.height)
    cap.set(cv2.CAP_PROP_FPS, cfg.fps)
    for w in lock_controls(cap, cfg):
        print(f"warning: camera: {w}")
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    print(f"camera {cfg.index}: {w}x{h} @ {cap.get(cv2.CAP_PROP_FPS):g} fps")
    return cap
