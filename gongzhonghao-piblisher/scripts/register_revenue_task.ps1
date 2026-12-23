# Preview or register wechat-mp-revenue-daily. Production registration requires the explicit environment switch.
param(
    [switch]$Apply,
    [switch]$Preview
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$TaskName = "wechat-mp-revenue-daily"
$Script = Join-Path $ProjectRoot "scripts\revenue_daily.ps1"
$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
$legacy = Get-ScheduledTask -TaskName "wechat-mp-daily-scrape-sync" -ErrorAction SilentlyContinue

Write-Host "legacy_task_present=$([bool]$legacy) revenue_task_present=$([bool]$existing)"
Write-Host "PLAN 09:30 first / 14:00 retry_pending / 20:00 final_check"
Write-Host "History repair once daily after final check; weekly reconcile on Monday."

if ($existing -and -not $Apply) {
    Write-Host "PREVIEW: task already exists, registration skipped to avoid duplicates."
    exit 0
}

if (-not $Apply -or $Preview) {
    Write-Host "PREVIEW: would register $TaskName using $Script"
    Write-Host "Production registration is blocked until explicit authorization."
    exit 0
}

if ($env:WECHAT_PHASE6_ALLOW_PRODUCTION -ne "1") {
    throw "未经明确生产授权，禁止注册正式收入定时任务"
}

if ($existing) {
    Write-Host "IDEMPOTENT: $TaskName already registered."
    exit 0
}

$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$Script`" -Apply" -WorkingDirectory $ProjectRoot
$triggers = @(
    (New-ScheduledTaskTrigger -Daily -At 09:30),
    (New-ScheduledTaskTrigger -Daily -At 14:00),
    (New-ScheduledTaskTrigger -Daily -At 20:00)
)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Principal $principal -Settings $settings | Out-Null
Write-Host "REGISTERED $TaskName"
