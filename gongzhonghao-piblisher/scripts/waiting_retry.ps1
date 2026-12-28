# Retry only morning waiting works. Default is CheckOnly. Does not register scheduled tasks.
param(
    [switch]$Apply,
    [switch]$Final,
    [switch]$Headless,
    [switch]$Isolated,
    [switch]$Production,
    [string]$ReuseDir = "",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $env:LOCALAPPDATA "ms-playwright"
$Python = "C:\Users\Dream\AppData\Local\Programs\Python\Python314\python.exe"
if (-not (Test-Path $Python)) { throw "固定 Python 解释器不存在: $Python" }

$PinSrc = $env:WECHAT_PINNED_SRC
if (-not $PinSrc) {
    $pointer = Join-Path $ProjectRoot ".wechat-mp-data\releases\CURRENT_PIN.txt"
    if (Test-Path $pointer) {
        $pin = (Get-Content $pointer -Raw).Trim()
        $PinSrc = Join-Path $ProjectRoot ".wechat-mp-data\releases\$pin\src"
    }
}
if ($PinSrc -and (Test-Path (Join-Path $PinSrc "wechat_mp_publisher"))) {
    $env:WECHAT_PINNED_SRC = $PinSrc
    $env:PYTHONPATH = "$PinSrc;D:\Project\python"
} else {
    throw "等待出数任务拒绝回退到开发工作区：未找到 CURRENT_PIN"
}

$LogDir = Join-Path $ProjectRoot ".wechat-mp-data\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$LogFile = Join-Path $LogDir ("waiting_" + $Stamp + ".log")

if ($Isolated -or (-not $Production -and ($Apply -or $DryRun))) {
    $runtime = Join-Path $ProjectRoot ".wechat-mp-data\phase7_deploy\waiting_isolated"
    New-Item -ItemType Directory -Force -Path $runtime | Out-Null
    $isoDb = Join-Path $runtime "publisher.db"
    if (-not (Test-Path $isoDb)) {
        & $Python -c "from pathlib import Path; from wechat_mp_publisher.core.analytics.isolated_live import copy_production_db; copy_production_db(Path(r'$isoDb'))"
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    $env:PUBLISHER_DB = $isoDb
    $env:WECHAT_RUNTIME_DIR = $runtime
    $env:WECHAT_DOWNLOADS_DIR = Join-Path $runtime "downloads"
    $env:WECHAT_WAITING_DIR = Join-Path $runtime "waiting"
    $env:WECHAT_SHADOW_HOME = Join-Path $runtime "shadow5"
    $env:SPREADSHEET_ID = "1r9nE3ThqD4XHYodv_CfbDL9ZOicDwLrRLgKEaiSjA9I"
} elseif ($Production) {
    if ($env:WECHAT_PHASE6_ALLOW_PRODUCTION -ne "1") {
        throw "生产 Apply 需要 WECHAT_PHASE6_ALLOW_PRODUCTION=1"
    }
    $env:PUBLISHER_DB = "C:\Users\Dream\.publisher\publisher.db"
}

$argsList = @("-m", "wechat_mp_publisher.cli", "stats-waiting-retry")
if ($DryRun) {
    $argsList += "--dry-run"
    if ($ReuseDir) { $argsList += @("--reuse-dir", $ReuseDir) }
} elseif ($Apply) {
    $argsList += "--apply"
} else {
    $argsList += "--check-only"
}
if ($Final) { $argsList += "--final" }
if ($Headless) { $argsList += "--headless" }
if ($ReuseDir -and -not $DryRun) { $argsList += @("--reuse-dir", $ReuseDir) }
if ($Apply) { $argsList += "--no-sync" }

foreach ($k in @("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")) {
    Remove-Item -Path "Env:$k" -ErrorAction SilentlyContinue
}
$env:NO_PROXY = "*"
$env:no_proxy = "*"

$prev = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& $Python @argsList 1> $LogFile 2> ($LogFile + ".err")
$code = $LASTEXITCODE
if ($Apply -and $code -eq 0) {
    foreach ($k in @("NO_PROXY", "no_proxy")) { Remove-Item -Path "Env:$k" -ErrorAction SilentlyContinue }
    foreach ($p in @(7897, 7890, 10809, 7891, 1080)) {
        try {
            $ok = Test-NetConnection -ComputerName 127.0.0.1 -Port $p -WarningAction SilentlyContinue
            if ($ok.TcpTestSucceeded) {
                $proxy = "http://127.0.0.1:$p"
                $env:HTTP_PROXY = $proxy
                $env:HTTPS_PROXY = $proxy
                break
            }
        } catch {}
    }
    & $Python -m wechat_mp_publisher.cli sync 1>> $LogFile 2>> ($LogFile + ".err")
    if ($LASTEXITCODE -ne 0) { $code = $LASTEXITCODE }
}
$ErrorActionPreference = $prev
Get-Content $LogFile -ErrorAction SilentlyContinue | ForEach-Object { Write-Host $_ }
Get-Content ($LogFile + ".err") -ErrorAction SilentlyContinue | ForEach-Object { Write-Host $_ }
exit $code
