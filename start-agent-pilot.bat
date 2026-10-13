@echo off
chcp 65001 >nul
cd /d "%~dp0"

where npm.cmd >nul 2>&1
if errorlevel 1 (
  echo 未检测到 Node.js。请先安装 Node.js 20 或更高版本。
  pause
  exit /b 1
)

if not exist "backend\.venv\Scripts\python.exe" (
  echo 未找到 Python 3.12 虚拟环境。请先运行：
  echo py -V:Astral/CPython3.12.13 -m venv backend\.venv
  echo backend\.venv\Scripts\python.exe -m pip install -e ".\backend[test]"
  pause
  exit /b 1
)

if not exist "backend\.env" (
  echo 未找到 backend\.env。请先复制并填写配置：
  echo copy backend\.env.example backend\.env
  pause
  exit /b 1
)

if not exist node_modules (
  echo 正在安装前端依赖...
  call npm.cmd ci
  if errorlevel 1 exit /b 1
)

echo 正在构建前端...
call npm.cmd run build
if errorlevel 1 exit /b 1

echo 正在启动 1688 Agent 试用版：http://127.0.0.1:8131
pushd backend
set PYTHONUTF8=1
call .venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8131
set SERVER_EXIT=%ERRORLEVEL%
popd
exit /b %SERVER_EXIT%
