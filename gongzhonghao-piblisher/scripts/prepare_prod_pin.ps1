# Prepare a pinned production runtime copy. Does not change scheduled tasks.
param(
    [string]$PinName = "",
    [ValidateSet("current", "previous", "none")]
    [string]$Role = "current"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$ReleaseHome = Join-Path $ProjectRoot ".wechat-mp-data\releases"
$CurrentFile = Join-Path $ReleaseHome "CURRENT_PIN.txt"
$PreviousFile = Join-Path $ReleaseHome "PREVIOUS_PIN.txt"
if (-not $PinName) { $PinName = Get-Date -Format "yyyyMMdd_HHmmss" }
$ReleaseRoot = Join-Path $ReleaseHome $PinName
$SrcDest = Join-Path $ReleaseRoot "src"
if (Test-Path $SrcDest) { Remove-Item -Recurse -Force $SrcDest }
New-Item -ItemType Directory -Force -Path $SrcDest | Out-Null
Copy-Item -Recurse -Force (Join-Path $ProjectRoot "src\wechat_mp_publisher") (Join-Path $SrcDest "wechat_mp_publisher")
$scriptsDest = Join-Path $ReleaseRoot "scripts"
New-Item -ItemType Directory -Force -Path $scriptsDest | Out-Null
foreach ($name in @("daily_scrape_sync.ps1", "revenue_daily.ps1", "waiting_retry.ps1", "prod_pinned_daily.ps1", "prod_rollback_pin.ps1", "register_phase7_tasks.ps1")) {
    $src = Join-Path $ProjectRoot "scripts\$name"
    if (Test-Path $src) { Copy-Item -Force $src $scriptsDest }
}
if (Test-Path (Join-Path $ProjectRoot "wechat.revenue.toml")) {
    Copy-Item -Force (Join-Path $ProjectRoot "wechat.revenue.toml") $ReleaseRoot
}

$Python = "C:\Users\Dream\AppData\Local\Programs\Python\Python314\python.exe"
$hashes = @()
Get-ChildItem -Path $SrcDest -Recurse -File | ForEach-Object {
    $hashes += [ordered]@{
        path = $_.FullName.Substring($ReleaseRoot.Length + 1)
        sha256 = (Get-FileHash -Algorithm SHA256 $_.FullName).Hash.ToLowerInvariant()
    }
}
$manifest = [ordered]@{
    pin = $PinName
    role = $Role
    created_at = (Get-Date -Format "yyyy-MM-ddTHH:mm:ss")
    python = $Python
    source = $SrcDest
    production_db = "C:\Users\Dream\.publisher\publisher.db"
    file_count = $hashes.Count
    files = $hashes
    note = "Scheduled task is not switched by this script. Live 09:00 still uses workspace editable code unless WECHAT_PINNED_SRC is set by a separately registered entry."
}
$manifestPath = Join-Path $ReleaseRoot "PIN.json"
($manifest | ConvertTo-Json -Depth 5) | Set-Content -Path $manifestPath -Encoding UTF8

New-Item -ItemType Directory -Force -Path $ReleaseHome | Out-Null
if ($Role -eq "current") { Set-Content -Path $CurrentFile -Value $PinName -Encoding UTF8 }
if ($Role -eq "previous") { Set-Content -Path $PreviousFile -Value $PinName -Encoding UTF8 }
Write-Host "PINNED $PinName role=$Role"
Write-Host "RELEASE $ReleaseRoot"
Write-Host "Scheduled tasks unchanged."
