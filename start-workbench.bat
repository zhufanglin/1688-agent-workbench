@echo off
chcp 65001 >nul
cd /d "%~dp0"
where npm.cmd >nul 2>&1
if errorlevel 1 (
  echo 未检测到 Node.js。请先安装 Node.js 20 或更高版本。
  pause
  exit /b 1
)
if not exist node_modules (
  echo 正在安装项目依赖...
  call npm.cmd install
  if errorlevel 1 exit /b 1
)
echo 正在启动 1688 专项 Agent 工作台...
call npm.cmd run dev
