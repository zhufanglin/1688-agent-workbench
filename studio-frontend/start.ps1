param([int]$Port = 8142)
$ErrorActionPreference = 'Stop'
$studioRoot = $PSScriptRoot
$studioPython = Join-Path $studioRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $studioPython)) {
    $studioPython = Join-Path (Split-Path $studioRoot -Parent) '1688-agent-workbench/backend/.venv/Scripts/python.exe'
}
if (-not (Test-Path -LiteralPath $studioPython)) { throw '请先创建独立 .venv 并安装 requirements.txt。' }
if (-not (Test-Path -LiteralPath (Join-Path $studioRoot 'dist/index.html'))) {
    Push-Location $studioRoot
    try { npm ci --no-audit --no-fund; if ($LASTEXITCODE -ne 0) { throw '依赖安装失败' }; npm run build; if ($LASTEXITCODE -ne 0) { throw '前端构建失败' } } finally { Pop-Location }
}
function Test-StudioReady {
    try {
        $studioHealth = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/catalog" -TimeoutSec 2
        return ('image25' -in @($studioHealth.models.id) -and $studioHealth.templates.Count -gt 0 -and $studioHealth.skills.Count -gt 0)
    } catch { return $false }
}
$studioListener = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
if ($studioListener) {
    if (Test-StudioReady) { Write-Output "电商创作台已就绪：http://127.0.0.1:$Port"; exit 0 }
    throw "端口 $Port 已占用，但创作台接口未通过检查。请查看服务日志；未启动重复进程。"
}
$studioScript = Join-Path $studioRoot 'run.py'
$studioArgs = @('-u', ('"' + $studioScript + '"'), '--port', $Port)
$studioProcess = Start-Process -FilePath $studioPython -ArgumentList $studioArgs -WorkingDirectory $studioRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $studioRoot 'server.out.log') -RedirectStandardError (Join-Path $studioRoot 'server.err.log') -PassThru
for ($studioAttempt = 0; $studioAttempt -lt 20; $studioAttempt++) {
    if (Test-StudioReady) { Write-Output "电商创作台已就绪： http://127.0.0.1:$Port ，PID $($studioProcess.Id)"; exit 0 }
    $studioProcess.Refresh()
    if ($studioProcess.HasExited) { throw '创作台进程启动后退出，请查看 server.err.log。' }
    Start-Sleep -Milliseconds 500
}
throw '创作台启动后接口仍未就绪，请查看 server.err.log；未自动重试启动。' 
