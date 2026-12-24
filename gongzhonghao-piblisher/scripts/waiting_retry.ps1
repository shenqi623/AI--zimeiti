# Retry only morning waiting works. Default is CheckOnly. Does not register scheduled tasks.
param(
    [switch]$Apply,
    [switch]$Final,
    [switch]$Headless
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot
$Python = "C:\Users\Dream\AppData\Local\Programs\Python\Python314\python.exe"
$argsList = @("-m", "wechat_mp_publisher.cli", "stats-waiting-retry")
if ($Apply) { $argsList += "--apply" } else { $argsList += "--check-only" }
if ($Final) { $argsList += "--final" }
if ($Headless) { $argsList += "--headless" }
& $Python @argsList
exit $LASTEXITCODE
