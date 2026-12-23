# Independent revenue collection. Does not replace the 09:00 article scrape.
param(
    [ValidateSet("first", "retry_pending", "final_check", "history_repair", "weekly_reconcile", "")]
    [string]$Kind = "",
    [switch]$Apply,
    [switch]$Preview
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot
$env:PYTHONUTF8 = "1"
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $env:LOCALAPPDATA "ms-playwright"
$env:PUBLISHER_DB = "C:\Users\Dream\.publisher\publisher.db"

$Python = Join-Path $env:LOCALAPPDATA "Programs\Python\Python314\python.exe"
if (-not (Test-Path $Python)) { $Python = (Get-Command python -ErrorAction Stop).Source }

$LogDir = Join-Path $ProjectRoot ".wechat-mp-data\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$LogFile = Join-Path $LogDir "revenue_$Stamp.log"

function Get-RevenueKind {
    $now = Get-Date
    if ($now.Hour -lt 14) { return "first" }
    if ($now.Hour -lt 20) { return "retry_pending" }
    return "final_check"
}

if (-not $Kind) { $Kind = Get-RevenueKind }

$argsList = @("-m", "wechat_mp_publisher.cli", "revenue-job", "--kind", $Kind)
if ($Apply) {
    $argsList += "--apply"
    $env:WECHAT_PHASE6_ALLOW_PRODUCTION = "1"
}

if ($Preview) {
    Write-Host "PREVIEW task=wechat-mp-revenue-daily kind=$Kind apply=$Apply"
    Write-Host ("CMD " + $Python + " " + ($argsList -join " "))
    Write-Host "Existing 09:00 task wechat-mp-daily-scrape-sync is unchanged."
    exit 0
}

& $Python @argsList *>> $LogFile
$code = $LASTEXITCODE
if ($Apply -and $code -eq 0) {
    $env:WECHAT_PHASE6_ALLOW_PRODUCTION = "1"
    & $Python -m wechat_mp_publisher.cli revenue-sync --production *>> $LogFile
    if ($LASTEXITCODE -ne 0) { $code = $LASTEXITCODE }
    $now = Get-Date
    if ($now.Hour -ge 20) {
        & $Python -m wechat_mp_publisher.cli revenue-job --kind history_repair --apply *>> $LogFile
        if ((Get-Date).DayOfWeek -eq "Monday") {
            & $Python -m wechat_mp_publisher.cli revenue-job --kind weekly_reconcile --apply *>> $LogFile
        }
        & $Python -m wechat_mp_publisher.cli revenue-sync --production *>> $LogFile
    }
}
exit $code
