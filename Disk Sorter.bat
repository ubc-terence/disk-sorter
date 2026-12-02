@echo off
rem Double-click in Explorer to open the disk sorter launcher.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m disk_sorter.gui
if errorlevel 1 pause
