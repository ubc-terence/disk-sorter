#!/bin/sh
# Double-click in Finder to open the disk sorter launcher.
cd "$(dirname "$0")" && exec .venv/bin/python -m disk_sorter.gui
