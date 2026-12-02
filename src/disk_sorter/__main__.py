"""python -m disk_sorter [--config config.toml] [--calibrate] [--no-serial] [--camera N] [--port PATH]
                      [--stdin-commands] [--list-cameras]"""
import argparse

from .app import run
from .config import load_config


def main(argv=None):
    p = argparse.ArgumentParser(prog="disk_sorter", description=__doc__)
    p.add_argument("--config", default="config.toml", help="TOML settings file")
    p.add_argument("--calibrate", action="store_true", help="start with the calibration overlay")
    p.add_argument("--no-serial", action="store_true", help="don't open the serial port")
    p.add_argument("--camera", type=int, help="override [camera] index")
    p.add_argument("--port", help="override [serial] port")
    p.add_argument("--stdin-commands", action="store_true",
                   help="also read key commands, one line at a time, from stdin")
    p.add_argument("--list-cameras", action="store_true",
                   help="save a snapshot from each camera index and exit")
    args = p.parse_args(argv)
    if args.list_cameras:
        from .camera import list_cameras
        list_cameras()
        return
    cfg = load_config(args.config)
    if args.camera is not None:
        cfg.camera.index = args.camera
    if args.port is not None:
        cfg.serial.port = args.port
    run(cfg, calibrate=args.calibrate, use_serial=not args.no_serial,
        stdin_commands=args.stdin_commands, config_path=args.config)


if __name__ == "__main__":
    main()
