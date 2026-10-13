@echo off
rem Keep the workbench alive: if it stops responding, start it again.
rem Leave this window open while you work; close it (or press Ctrl+C) to stop watching.
rem The workbench itself keeps running after this window is closed.
setlocal
cd /d "%~dp0"
set "PY=backend\.venv\Scripts\python.exe"
"%PY%" scripts\workbench_ctl.py watch %*
echo.
pause
