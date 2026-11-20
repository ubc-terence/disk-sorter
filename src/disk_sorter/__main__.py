"""python -m disk_sorter [--config config.toml] [--calibrate] [--no-serial] [--camera N]"""
import argparse

from .app import run
from .config import load_config


def main(argv=None):
    p = argparse.ArgumentParser(prog="disk_sorter", description=__doc__)
    p.add_argument("--config", default="config.toml", help="TOML settings file")
    p.add_argument("--calibrate", action="store_true", help="start with the calibration overlay")
    p.add_argument("--no-serial", action="store_true", help="don't open the serial port")
    p.add_argument("--camera", type=int, help="override [camera] index")
    args = p.parse_args(argv)
    cfg = load_config(args.config)
    if args.camera is not None:
        cfg.camera.index = args.camera
    run(cfg, calibrate=args.calibrate, use_serial=not args.no_serial)


if __name__ == "__main__":
    main()
