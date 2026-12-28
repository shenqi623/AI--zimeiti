# Register commands for review. This script does not register unless -ConfirmRegister is passed.
param(
    [switch]$ConfirmRegister
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$pinned = Join-Path $ProjectRoot "scripts\prod_pinned_daily.ps1"
$waiting = Join-Path $ProjectRoot "scripts\waiting_retry.ps1"
$rollbackPin = Join-Path $ProjectRoot "scripts\prod_rollback_pin.ps1"
$liveDaily = Join-Path $ProjectRoot "scripts\daily_scrape_sync.ps1"

$tr0900 = "cmd.exe /c `"set WECHAT_PHASE6_ALLOW_PRODUCTION=1&& powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$pinned`" -Which current -Production`""
$tr1300 = "cmd.exe /c `"set WECHAT_PHASE6_ALLOW_PRODUCTION=1&& powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$waiting`" -Apply -Production`""
$tr2025 = "cmd.exe /c `"set WECHAT_PHASE6_ALLOW_PRODUCTION=1&& powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$waiting`" -Apply -Final -Production`""
$trRollback0900 = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$liveDaily`""

Write-Host "CHECK 09:00"
Write-Host "schtasks /Query /TN wechat-mp-daily-scrape-sync /V /FO LIST"
Write-Host "CHECK 13:00 / 20:25"
Write-Host "schtasks /Query /TN wechat-mp-waiting-retry-1300 /V /FO LIST"
Write-Host "schtasks /Query /TN wechat-mp-waiting-retry-2025 /V /FO LIST"
Write-Host "CHECK revenue unchanged"
Write-Host "schtasks /Query /TN wechat-mp-revenue-daily /V /FO LIST"
Write-Host "CHECK pin pointers"
Write-Host "Get-Content `"$ProjectRoot\.wechat-mp-data\releases\CURRENT_PIN.txt`""
Write-Host "Get-Content `"$ProjectRoot\.wechat-mp-data\releases\PREVIOUS_PIN.txt`""

Write-Host "REGISTER 09:00 pinned execute, legacy scrape inside v2 flow"
Write-Host "schtasks /Create /TN wechat-mp-daily-scrape-sync /F /SC DAILY /ST 09:00 /TR `"$tr0900`""
Write-Host "REGISTER 13:00 waiting retry apply"
Write-Host "schtasks /Create /TN wechat-mp-waiting-retry-1300 /F /SC DAILY /ST 13:00 /TR `"$tr1300`""
Write-Host "REGISTER 20:25 final waiting retry, after 20:00 revenue"
Write-Host "schtasks /Create /TN wechat-mp-waiting-retry-2025 /F /SC DAILY /ST 20:25 /TR `"$tr2025`""
Write-Host "REGISTER 20:00 final waiting retry only if revenue lock wait is accepted"
Write-Host "schtasks /Create /TN wechat-mp-waiting-retry-2000 /F /SC DAILY /ST 20:00 /TR `"$tr2025`""

Write-Host "ROLLBACK 09:00 to current live command"
Write-Host "schtasks /Create /TN wechat-mp-daily-scrape-sync /F /SC DAILY /ST 09:00 /TR `"$trRollback0900`""
Write-Host "ROLLBACK waiting tasks"
Write-Host "schtasks /Delete /TN wechat-mp-waiting-retry-1300 /F"
Write-Host "schtasks /Delete /TN wechat-mp-waiting-retry-2025 /F"
Write-Host "schtasks /Delete /TN wechat-mp-waiting-retry-2000 /F"
Write-Host "ROLLBACK pin pointer"
Write-Host "powershell -NoProfile -ExecutionPolicy Bypass -File `"$rollbackPin`""
Write-Host "ROLLBACK production db from pre-launch backup if a later confirmed write must be undone"
Write-Host "Copy-Item -Force `"$ProjectRoot\.wechat-mp-data\releases\backup_20261224_pre_launch\publisher.db`" `"C:\Users\Dream\.publisher\publisher.db`""

if (-not $ConfirmRegister) {
    Write-Host "未确认注册。以上命令仅供审核，本脚本没有改 Windows 任务。"
    exit 0
}
throw "正式注册仍等待最终确认，拒绝执行。"
