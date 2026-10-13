@echo off
chcp 65001 >nul
cd /d "%~dp0"
where npm.cmd >nul 2>&1
if errorlevel 1 (
  echo 未检测到 Node.js。请先安装 Node.js 20 或更高版本。
  pause
  exit /b 1
)
call npm.cmd ci
if errorlevel 1 exit /b 1
call npm.cmd run check
if errorlevel 1 exit /b 1
echo 生产构建已生成到 dist 目录。
echo 验证通过。运行以下命令启动单进程试用环境：
echo start-agent-pilot.bat
pause
