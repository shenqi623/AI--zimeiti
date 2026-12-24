# Candidate production entry that runs a pinned code copy.
# Not registered in Windows Task Scheduler. The live 09:00 task still calls daily_scrape_sync.ps1.
param(
    [string]$PinName = "",
    [switch]$CheckOnly,
    [ValidateSet("current", "previous")]
    [string]$Which = "current"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
if (-not $PinName) {
    $pointer = if ($Which -eq "previous") { "PREVIOUS_PIN.txt" } else { "CURRENT_PIN.txt" }
    $current = Join-Path $ProjectRoot ".wechat-mp-data\releases\$pointer"
    if (-not (Test-Path $current)) { throw "缺少 $pointer，先运行 prepare_prod_pin.ps1" }
    $PinName = (Get-Content $current -Raw).Trim()
}
$ReleaseRoot = Join-Path $ProjectRoot ".wechat-mp-data\releases\$PinName"
$PinSrc = Join-Path $ReleaseRoot "src"
if (-not (Test-Path (Join-Path $PinSrc "wechat_mp_publisher"))) {
    throw "钉住的生产代码不存在: $PinSrc"
}

$env:WECHAT_PINNED_SRC = $PinSrc
$env:PYTHONPATH = $PinSrc
$env:PUBLISHER_DB = "C:\Users\Dream\.publisher\publisher.db"
$env:WECHAT_PINNED_RELEASE = $ReleaseRoot
Write-Host "PINNED_RELEASE=$ReleaseRoot"
Write-Host "PYTHONPATH=$PinSrc"
Write-Host "PUBLISHER_DB=$($env:PUBLISHER_DB)"
Write-Host "NOTE: live scheduled task is unchanged and still uses editable workspace code."

$Python = "C:\Users\Dream\AppData\Local\Programs\Python\Python314\python.exe"
& $Python -c "import wechat_mp_publisher, pathlib; print(pathlib.Path(wechat_mp_publisher.__file__).resolve())"
& $Python -c "from wechat_mp_publisher.core.paths import default_data_dir; print(default_data_dir())"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if ($CheckOnly) { exit 0 }
Write-Host "CheckOnly omitted. This candidate entry does not start production scrape unless an operator later registers it."
exit 0
