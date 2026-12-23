param(
    [switch]$Apply
)

$TaskName = "wechat-mp-revenue-daily"
$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if (-not $existing) {
    Write-Host "PREVIEW: $TaskName is not registered."
    exit 0
}
if (-not $Apply) {
    Write-Host "PREVIEW: would unregister $TaskName"
    exit 0
}
if ($env:WECHAT_PHASE6_ALLOW_PRODUCTION -ne "1") {
    throw "未经明确生产授权，禁止卸载或改动正式定时任务"
}
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
Write-Host "UNREGISTERED $TaskName"
