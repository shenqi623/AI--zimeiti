# 每日采集公众号数据并同步 Google Sheets
# 由 Windows 任务计划程序在 09:00 触发。
param(
    [int]$Days = 7,
    [string]$Mode = "all",
    [ValidateSet("legacy", "full", "shadow", "incremental")]
    [string]$CollectionMode = "legacy",
    [switch]$Headless,
    [switch]$SelfTest
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

# Playwright 使用本机浏览器缓存（避免沙箱/临时目录缺 chrome）
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $env:LOCALAPPDATA "ms-playwright"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$script:Utf8 = New-Object System.Text.UTF8Encoding $false

function Clear-ProxyEnv {
    foreach ($k in @(
            "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
            "http_proxy", "https_proxy", "all_proxy", "no_proxy"
        )) {
        Remove-Item -Path "Env:$k" -ErrorAction SilentlyContinue
    }
}

function Enable-LocalProxyForGoogle {
    # Google Sheets 在国内通常需要本地代理；微信采集必须直连，二者分开设置
    Clear-ProxyEnv
    $ports = @(7897, 7890, 10809, 7891, 1080)
    foreach ($p in $ports) {
        try {
            $ok = Test-NetConnection -ComputerName 127.0.0.1 -Port $p -WarningAction SilentlyContinue
            if ($ok.TcpTestSucceeded) {
                $proxy = "http://127.0.0.1:$p"
                $env:HTTP_PROXY = $proxy
                $env:HTTPS_PROXY = $proxy
                $env:http_proxy = $proxy
                $env:https_proxy = $proxy
                Write-Log "Google sync proxy=$proxy"
                return
            }
        } catch {}
    }
    Write-Log "WARN: 未检测到本地代理端口，sync 可能连不上 Google"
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

function Invoke-NativeLogged {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$ArgumentList = @(),
        [Parameter(Mandatory = $true)][string]$LogFile,
        [string]$Stage = "native",
        [string]$WorkingDirectory = $ProjectRoot
    )

    $started = Get-Date
    $argText = ($ArgumentList | ForEach-Object { ConvertTo-NativeArgument $_ }) -join " "
    Write-Log ("BEGIN {0} start={1} cmd={2} {3}" -f $Stage, $started.ToString("yyyy-MM-dd HH:mm:ss"), $FilePath, ($ArgumentList -join " "))

    $stdoutText = ""
    $stderrText = ""
    $exitCode = 1
    $reason = ""
    try {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $FilePath
        $psi.Arguments = $argText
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
        Stage     = $Stage
        ExitCode  = $exitCode
        Elapsed   = $elapsed
        Reason    = $reason
        StdOut    = $stdoutText
        StdErr    = $stderrText
        Started   = $started
        Ended     = $ended
    }
}

function Invoke-ShadowStage([string]$Phase, [string]$Codes = "unknown") {
    if ($CollectionMode -ne "legacy" -or !(Test-Path (Join-Path $ShadowRoot "ledger.json")) -or
        (Test-Path (Join-Path $ShadowRoot "paused")) -or ($Phase -ne "sync" -and (Test-Path (Join-Path $ShadowRoot "final.json")))) { return 0 }
    $result = Invoke-NativeLogged -FilePath $ShadowPython -ArgumentList @(
        "-m", "wechat_mp_publisher.core.analytics.shadow_run", $Phase, "--codes", $Codes
    ) -LogFile $LogFile -Stage ("shadow-" + $Phase)
    if ($result.ExitCode -ne 0) {
        Write-Log ("Shadow {0} failed: {1}" -f $Phase, $result.Reason)
    } else {
        Write-Log ("Shadow {0} exit=0" -f $Phase)
    }
    return $result.ExitCode
}

function Invoke-SelfTest {
    $Python = "C:\Users\Dream\AppData\Local\Programs\Python\Python314\python.exe"
    if (-not (Test-Path $Python)) {
        $Python = (Get-Command python -ErrorAction Stop).Source
    }
    $tmp = Join-Path $env:TEMP ("wechat_native_selftest_" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    $log = Join-Path $tmp "selftest.log"
    $py = Join-Path $tmp "cases.py"
    $cnDir = Join-Path $tmp "中文路径"
    New-Item -ItemType Directory -Force -Path $cnDir | Out-Null
    @'
import sys
mode = sys.argv[1]
if mode == "stdout0":
    print("stdout-ok")
    sys.exit(0)
if mode == "stderr0":
    print("[wechat] database=C:\\Users\\Dream\\.publisher\\publisher.db account=wxea32786210638e43 schema=31 incremental=1", file=sys.stderr)
    sys.exit(0)
if mode == "both0":
    print("stdout-ok")
    print("stderr-ok", file=sys.stderr)
    sys.exit(0)
if mode == "fail1":
    print("real-failure", file=sys.stderr)
    sys.exit(1)
if mode == "silent1":
    sys.exit(1)
if mode == "traceback":
    raise RuntimeError("boom-中文")
if mode == "chinese":
    print("中文标准输出：颐和园")
    print("中文标准错误：采集失败", file=sys.stderr)
    sys.exit(0)
raise SystemExit("unknown")
'@ | ForEach-Object { [System.IO.File]::WriteAllText($py, $_, $script:Utf8) }

    $script:failed = 0
    function Assert-Case([string]$Name, $Result, [int]$ExpectExit, [string[]]$MustContain) {
        $ok = $true
        if ($Result.ExitCode -ne $ExpectExit) {
            Write-Host ("FAIL {0}: exit {1} != {2}" -f $Name, $Result.ExitCode, $ExpectExit)
            $ok = $false
        }
        $blob = ($Result.StdOut + "`n" + $Result.StdErr + "`n" + [System.IO.File]::ReadAllText($log, $script:Utf8))
        foreach ($item in $MustContain) {
            if (-not $blob.Contains($item)) {
                Write-Host ("FAIL {0}: missing {1}" -f $Name, $item)
                Write-Host ("FAIL {0}: stdout={1}" -f $Name, $Result.StdOut)
                Write-Host ("FAIL {0}: stderr={1}" -f $Name, $Result.StdErr)
                $ok = $false
            }
        }
        if ($ok) { Write-Host ("PASS {0} exit={1}" -f $Name, $Result.ExitCode) }
        else { $script:failed += 1 }
    }

    $r = Invoke-NativeLogged -FilePath $Python -ArgumentList @($py, "stdout0") -LogFile $log -Stage "stdout0" -WorkingDirectory $cnDir
    Assert-Case "stdout0" $r 0 @("stdout-ok")
    $r = Invoke-NativeLogged -FilePath $Python -ArgumentList @($py, "stderr0") -LogFile $log -Stage "stderr0" -WorkingDirectory $cnDir
    Assert-Case "stderr0" $r 0 @("[wechat] database=")
    $r = Invoke-NativeLogged -FilePath $Python -ArgumentList @($py, "both0") -LogFile $log -Stage "both0" -WorkingDirectory $cnDir
    Assert-Case "both0" $r 0 @("stdout-ok", "stderr-ok")
    $r = Invoke-NativeLogged -FilePath $Python -ArgumentList @($py, "fail1") -LogFile $log -Stage "fail1" -WorkingDirectory $cnDir
    Assert-Case "fail1" $r 1 @("real-failure")
    if ($r.ExitCode -eq 0) { Write-Host "FAIL fail1 hidden"; $failed += 1 }
    $r = Invoke-NativeLogged -FilePath $Python -ArgumentList @($py, "silent1") -LogFile $log -Stage "silent1" -WorkingDirectory $cnDir
    Assert-Case "silent1" $r 1 @("exit=1")
    $r = Invoke-NativeLogged -FilePath $Python -ArgumentList @($py, "traceback") -LogFile $log -Stage "traceback" -WorkingDirectory $cnDir
    Assert-Case "traceback" $r 1 @("Traceback", "boom-中文")
    $r = Invoke-NativeLogged -FilePath $Python -ArgumentList @($py, "chinese") -LogFile $log -Stage "chinese" -WorkingDirectory $cnDir
    Assert-Case "chinese" $r 0 @("中文标准输出：颐和园", "中文标准错误：采集失败")

    $bytes = [System.IO.File]::ReadAllBytes($log)
    $nul = @($bytes | Where-Object { $_ -eq 0 }).Count
    if ($nul -ne 0) {
        Write-Host ("FAIL log encoding nul_bytes=" + $nul)
        $failed += 1
    } else {
        Write-Host "PASS log utf-8 no mixed nul"
    }

    Remove-Item -Recurse -Force $tmp
    if ($failed -gt 0) {
        Write-Host ("SELFTEST failed=" + $failed)
        exit 1
    }
    Write-Host "SELFTEST ok"
    exit 0
}

# 采集阶段强制直连（不走 Clash）
Clear-ProxyEnv
$env:NO_PROXY = "*"
$env:no_proxy = "*"

function Write-Log([string]$Message) {
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Write-Utf8Log $LogFile ($line + [Environment]::NewLine)
    Write-Host $line
}

if ($SelfTest) {
    $LogFile = Join-Path $env:TEMP "wechat_native_selftest_host.log"
    Invoke-SelfTest
}

$LogDir = Join-Path $ProjectRoot ".wechat-mp-data\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$LogFile = Join-Path $LogDir "daily_$Stamp.log"
if (-not (Test-Path $LogFile)) {
    [System.IO.File]::WriteAllText($LogFile, "", $script:Utf8)
}

$WechatMp = $null
$CliPrefix = @()
$PinnedSrc = $env:WECHAT_PINNED_SRC
if ($PinnedSrc -and (Test-Path (Join-Path $PinnedSrc "wechat_mp_publisher"))) {
    $env:PYTHONPATH = $PinnedSrc
    $WechatMp = Join-Path $env:LOCALAPPDATA "Programs\Python\Python314\python.exe"
    if (-not (Test-Path $WechatMp)) { $WechatMp = (Get-Command python -ErrorAction Stop).Source }
    $CliPrefix = @("-m", "wechat_mp_publisher.cli")
    Write-Log "PINNED_SRC=$PinnedSrc"
} else {
    foreach ($candidate in @(
            (Join-Path $env:LOCALAPPDATA "Programs\Python\Python314\Scripts\wechat-mp.exe"),
            (Get-Command wechat-mp -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
        )) {
        if ($candidate -and (Test-Path $candidate)) {
            $WechatMp = $candidate
            break
        }
    }
}
if (-not $WechatMp) {
    Write-Log "ERROR: 找不到 wechat-mp.exe"
    exit 1
}

$scrapeArgs = @("stats-scrape", "--days", "$Days", "--mode", $Mode)
$syncArgs = @("sync")
if ($CollectionMode -ne "legacy") {
    $scrapeArgs = @("stats-daily", "--mode", $CollectionMode)
    $syncArgs = @("stats-daily", "--sync-only")
}
if ($Headless) {
    $scrapeArgs += "--headless"
}

# Shadow observes this same run. No change to legacy commands or their exit codes.
$ShadowPython = Join-Path $env:LOCALAPPDATA "Programs\Python\Python314\python.exe"
if (-not (Test-Path $ShadowPython)) {
    $ShadowPython = Join-Path (Split-Path -Parent (Split-Path -Parent $WechatMp)) "python.exe"
}
$ShadowRoot = Join-Path $ProjectRoot ".wechat-mp-data\shadow5"
[void](Invoke-ShadowStage "freeze")
$env:WECHAT_SHADOW_METER = "1"

function Invoke-ClassificationSync([string]$Stage) {
    Enable-LocalProxyForGoogle
    $env:WECHAT_PHASE6_ALLOW_PRODUCTION = "1"
    Write-Log "CMD $WechatMp classification-sync --apply"
    $result = Invoke-NativeLogged -FilePath $WechatMp -ArgumentList ($CliPrefix + @("classification-sync", "--apply")) -LogFile $LogFile -Stage $Stage
    if ($result.ExitCode -ne 0) {
        Write-Log ("classification-sync failed: {0}" -f $result.Reason)
    } else {
        Write-Log "classification-sync exit=0"
    }
    Clear-ProxyEnv
    $env:NO_PROXY = "*"
    $env:no_proxy = "*"
    return [int]$result.ExitCode
}

Write-Log "START project=$ProjectRoot"
$clsBefore = Invoke-ClassificationSync "classification-sync-before"
Write-Log "classification-sync-before exit=$clsBefore"
Write-Log "CMD $WechatMp $($scrapeArgs -join ' ')"

$scrapeResult = Invoke-NativeLogged -FilePath $WechatMp -ArgumentList ($CliPrefix + $scrapeArgs) -LogFile $LogFile -Stage "scrape"
$scrapeExit = [int]$scrapeResult.ExitCode
Write-Log "scrape exit=$scrapeExit"

if ($scrapeExit -ne 0) {
    Write-Log "采集失败，仍尝试 sync（可能有部分入库）"
}

Enable-LocalProxyForGoogle
Write-Log "CMD $WechatMp $($syncArgs -join ' ')"
$syncResult = Invoke-NativeLogged -FilePath $WechatMp -ArgumentList ($CliPrefix + $syncArgs) -LogFile $LogFile -Stage "sync"
$syncExit = [int]$syncResult.ExitCode
Write-Log "sync exit=$syncExit"

$clsAfter = Invoke-ClassificationSync "classification-sync-after"
Write-Log "classification-sync-after exit=$clsAfter"

Enable-LocalProxyForGoogle
Write-Log "CMD $WechatMp verify"
$verifyResult = Invoke-NativeLogged -FilePath $WechatMp -ArgumentList ($CliPrefix + @("verify")) -LogFile $LogFile -Stage "verify"
$verifyExit = [int]$verifyResult.ExitCode
Write-Log "verify exit=$verifyExit"

Remove-Item Env:WECHAT_SHADOW_METER -ErrorAction SilentlyContinue
[void](Invoke-ShadowStage "check")
Clear-ProxyEnv
$env:NO_PROXY = "*"
[void](Invoke-ShadowStage "observe" "$scrapeExit,$syncExit,$verifyExit")
if ($CollectionMode -eq "legacy" -and (Test-Path (Join-Path $ShadowRoot "ledger.json")) -and
    !(Test-Path (Join-Path $ShadowRoot "paused"))) {
    try {
        Enable-LocalProxyForGoogle
        [void](Invoke-ShadowStage "sync")
    } catch {
        Write-Log "Shadow report upload failed: $_"
    }
}

if ($scrapeExit -ne 0 -or $syncExit -ne 0 -or $verifyExit -ne 0 -or $clsAfter -ne 0) {
    Write-Log "DONE with errors scrape=$scrapeExit sync=$syncExit verify=$verifyExit classification=$clsAfter"
    exit 1
}
Write-Log "DONE ok"
exit 0
