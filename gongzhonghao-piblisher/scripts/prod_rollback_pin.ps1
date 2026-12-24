# Point CURRENT_PIN back to the previous pinned copy. Does not change scheduled tasks.
$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$ReleaseHome = Join-Path $ProjectRoot ".wechat-mp-data\releases"
$CurrentFile = Join-Path $ReleaseHome "CURRENT_PIN.txt"
$PreviousFile = Join-Path $ReleaseHome "PREVIOUS_PIN.txt"
if (-not (Test-Path $PreviousFile)) { throw "没有 PREVIOUS_PIN.txt，无法回滚钉住版本" }
$prev = (Get-Content $PreviousFile -Raw).Trim()
$prevRoot = Join-Path $ReleaseHome $prev
if (-not (Test-Path (Join-Path $prevRoot "src\wechat_mp_publisher"))) {
    throw "上一个钉住版本不存在: $prevRoot"
}
$cur = ""
if (Test-Path $CurrentFile) { $cur = (Get-Content $CurrentFile -Raw).Trim() }
Set-Content -Path $CurrentFile -Value $prev -Encoding UTF8
if ($cur) { Set-Content -Path $PreviousFile -Value $cur -Encoding UTF8 }
Write-Host "ROLLED_BACK_TO $prev"
Write-Host "Scheduled tasks unchanged."
