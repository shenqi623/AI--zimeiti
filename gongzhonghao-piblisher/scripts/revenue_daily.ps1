# Independent revenue collection. Does not replace the 09:00 article scrape.
param(
    [ValidateSet("first", "retry_pending", "final_check", "history_repair", "weekly_reconcile", "")]
    [string]$Kind = "",
    [switch]$Apply,
    [switch]$Preview,
    [switch]$SelfTest
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $env:LOCALAPPDATA "ms-playwright"
if (-not $env:PUBLISHER_DB) {
    $env:PUBLISHER_DB = "C:\Users\Dream\.publisher\publisher.db"
}

$Python = Join-Path $env:LOCALAPPDATA "Programs\Python\Python314\python.exe"
if (-not (Test-Path $Python)) { $Python = (Get-Command python -ErrorAction Stop).Source }

$script:Utf8 = New-Object System.Text.UTF8Encoding $false
if ($env:WECHAT_PINNED_SRC -and (Test-Path $env:WECHAT_PINNED_SRC)) {
    $env:PYTHONPATH = $env:WECHAT_PINNED_SRC
}

function ConvertTo-NativeArgument([string]$Value) {
    if ($null -eq $Value) { return '""' }
    if ($Value -eq "") { return '""' }
    if ($Value -notmatch '[\s"]') { return $Value }
    $escaped = [regex]::Replace($Value, '(\\*)"', '$1$1\"')
    $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
    return '"' + $escaped + '"'
}

function Write-Utf8Log([string]$Path, [string]$Text) {
    if ([string]::IsNullOrEmpty($Text)) { return }
    [System.IO.File]::AppendAllText($Path, $Text, $script:Utf8)
    if (-not $Text.EndsWith("`n")) {
        [System.IO.File]::AppendAllText($Path, [Environment]::NewLine, $script:Utf8)
    }
}

function Write-Log([string]$Message) {
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Write-Utf8Log $LogFile ($line + [Environment]::NewLine)
    Write-Host $line
}

function Invoke-NativeLogged {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$ArgumentList = @(),
        [Parameter(Mandatory = $true)][string]$LogFile,
        [string]$Stage = "native",
        [string]$WorkingDirectory = $ProjectRoot
    )

    $started = Get-Date
    Write-Log ("BEGIN {0} start={1} cmd={2} {3}" -f $Stage, $started.ToString("yyyy-MM-dd HH:mm:ss"), $FilePath, ($ArgumentList -join " "))

    $stdoutText = ""
    $stderrText = ""
    $exitCode = 1
    $reason = ""
    try {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $FilePath
        $psi.Arguments = (($ArgumentList | ForEach-Object { ConvertTo-NativeArgument $_ }) -join " ")
        $psi.WorkingDirectory = $WorkingDirectory
        $psi.UseShellExecute = $false
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.RedirectStandardInput = $false
        $psi.CreateNoWindow = $true
        $psi.StandardOutputEncoding = $script:Utf8
        $psi.StandardErrorEncoding = $script:Utf8

        $proc = New-Object System.Diagnostics.Process
        $proc.StartInfo = $psi
        [void]$proc.Start()
        $outTask = $proc.StandardOutput.ReadToEndAsync()
        $errTask = $proc.StandardError.ReadToEndAsync()
        $proc.WaitForExit()
        $stdoutText = $outTask.Result
        $stderrText = $errTask.Result
        $exitCode = $proc.ExitCode
        $proc.Dispose()
    } catch {
        $exitCode = 1
        $reason = $_.Exception.Message
        $stderrText = ($stderrText + [Environment]::NewLine + ($_ | Out-String)).Trim()
    }

    if ($stdoutText) { Write-Utf8Log $LogFile $stdoutText }
    if ($stderrText) { Write-Utf8Log $LogFile $stderrText }

    $ended = Get-Date
    $elapsed = [Math]::Round(($ended - $started).TotalSeconds, 2)
    if (-not $reason -and $exitCode -ne 0) {
        $tail = (($stderrText, $stdoutText) | Where-Object { $_ } | Select-Object -First 1)
        if ($tail) {
            $lines = @($tail -split "(\r\n|\n)" | Where-Object { $_ -and $_ -notmatch '^(\r\n|\n)$' })
            $reason = ($lines | Select-Object -Last 3) -join " | "
        } else {
            $reason = "exit=$exitCode"
        }
    }
    if ($exitCode -eq 0) {
        Write-Log ("END {0} exit=0 elapsed={1}s" -f $Stage, $elapsed)
    } else {
        Write-Log ("END {0} exit={1} elapsed={2}s reason={3}" -f $Stage, $exitCode, $elapsed, $reason)
    }

    $global:LASTEXITCODE = $exitCode
    return [pscustomobject]@{
        Stage    = $Stage
        ExitCode = $exitCode
        Elapsed  = $elapsed
        Reason   = $reason
        StdOut   = $stdoutText
        StdErr   = $stderrText
    }
}

function Get-RevenueKind {
    $now = Get-Date
    if ($now.Hour -lt 14) { return "first" }
    if ($now.Hour -lt 20) { return "retry_pending" }
    return "final_check"
}

if ($SelfTest) {
    $tmp = Join-Path $env:TEMP ("wechat_revenue_selftest_" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    $log = Join-Path $tmp "selftest.log"
    $py = Join-Path $tmp "cases.py"
    @'
import sys
mode = sys.argv[1]
if mode == "stderr0":
    print("[wechat] database=probe account=wx schema=1 incremental=-", file=sys.stderr)
    print("stdout-ok")
    sys.exit(0)
if mode == "fail1":
    print("real-failure", file=sys.stderr)
    sys.exit(1)
raise SystemExit("unknown")
'@ | ForEach-Object { [System.IO.File]::WriteAllText($py, $_, $script:Utf8) }
    $failed = 0
    $r = Invoke-NativeLogged -FilePath $Python -ArgumentList @($py, "stderr0") -LogFile $log -Stage "stderr0"
    if ($r.ExitCode -ne 0 -or -not (($r.StdErr + $r.StdOut) -match "database=probe") -or -not ($r.StdOut -match "stdout-ok")) {
        Write-Host "FAIL stderr0"
        $failed += 1
    } else { Write-Host "PASS stderr0" }
    $r = Invoke-NativeLogged -FilePath $Python -ArgumentList @($py, "fail1") -LogFile $log -Stage "fail1"
    if ($r.ExitCode -ne 1 -or -not ($r.StdErr -match "real-failure")) {
        Write-Host "FAIL fail1"
        $failed += 1
    } else { Write-Host "PASS fail1" }
    $text = [System.IO.File]::ReadAllText($log, $script:Utf8)
    if ($text -notmatch "database=probe" -or $text -notmatch "real-failure") {
        Write-Host "FAIL log capture"
        $failed += 1
    } else { Write-Host "PASS log capture" }
    Remove-Item -Recurse -Force $tmp
    if ($failed -gt 0) { exit 1 }
    Write-Host "SELFTEST ok"
    exit 0
}

$LogDir = Join-Path $ProjectRoot ".wechat-mp-data\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$LogFile = Join-Path $LogDir "revenue_$Stamp.log"
if (-not (Test-Path $LogFile)) {
    [System.IO.File]::WriteAllText($LogFile, "", $script:Utf8)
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

Write-Log "START revenue kind=$Kind apply=$Apply db=$($env:PUBLISHER_DB)"
$job = Invoke-NativeLogged -FilePath $Python -ArgumentList $argsList -LogFile $LogFile -Stage "revenue-job"
$code = [int]$job.ExitCode
if ($Apply -and $code -eq 0) {
    $env:WECHAT_PHASE6_ALLOW_PRODUCTION = "1"
    $sync = Invoke-NativeLogged -FilePath $Python -ArgumentList @("-m", "wechat_mp_publisher.cli", "revenue-sync", "--production") -LogFile $LogFile -Stage "revenue-sync"
    if ([int]$sync.ExitCode -ne 0) { $code = [int]$sync.ExitCode }
    $now = Get-Date
    if ($now.Hour -ge 20) {
        $repair = Invoke-NativeLogged -FilePath $Python -ArgumentList @("-m", "wechat_mp_publisher.cli", "revenue-job", "--kind", "history_repair", "--apply") -LogFile $LogFile -Stage "history_repair"
        if ((Get-Date).DayOfWeek -eq "Monday") {
            $week = Invoke-NativeLogged -FilePath $Python -ArgumentList @("-m", "wechat_mp_publisher.cli", "revenue-job", "--kind", "weekly_reconcile", "--apply") -LogFile $LogFile -Stage "weekly_reconcile"
            if ([int]$week.ExitCode -ne 0) { $code = [int]$week.ExitCode }
        }
        if ([int]$repair.ExitCode -ne 0) { $code = [int]$repair.ExitCode }
        $sync2 = Invoke-NativeLogged -FilePath $Python -ArgumentList @("-m", "wechat_mp_publisher.cli", "revenue-sync", "--production") -LogFile $LogFile -Stage "revenue-sync-final"
        if ([int]$sync2.ExitCode -ne 0) { $code = [int]$sync2.ExitCode }
    }
}
if ($code -eq 0) {
    Write-Log "DONE ok"
} else {
    Write-Log "DONE with errors exit=$code"
}
exit $code
