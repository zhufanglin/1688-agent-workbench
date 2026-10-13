@echo off
rem Stop the workbench that was started by start_workbench.cmd.
rem Only processes recorded in .run\workbench.pid are stopped; see the script header.
setlocal
cd /d "%~dp0"
set "PY=backend\.venv\Scripts\python.exe"
"%PY%" scripts\workbench_ctl.py stop %*
echo.
pause
