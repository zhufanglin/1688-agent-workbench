@echo off
rem One-click start for the local workbench.
rem ASCII-only on purpose: this file sits under a path containing non-ASCII characters,
rem and non-ASCII literals inside a .cmd can be mis-decoded by cmd.exe. All Chinese
rem output comes from the Python script instead.
rem
rem Double-click this file, or run it from a terminal. The service is started detached,
rem so closing this window will NOT stop the workbench.
rem No argument means "start"; other actions also work, e.g. start_workbench.cmd status
setlocal
cd /d "%~dp0"
set "PY=backend\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [ERROR] Python venv not found: %PY%
  echo Create it first:
  echo     python -m venv backend\.venv
  echo     backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
  echo.
  pause
  exit /b 1
)
"%PY%" scripts\workbench_ctl.py %*
echo.
pause
