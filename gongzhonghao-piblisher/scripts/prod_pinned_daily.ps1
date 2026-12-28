# Pinned production entry. CheckOnly inspects the runtime. Execute runs the pinned flow.
# Default Execute is isolated. Production write and task registration still need confirmation.
param(
    [string]$PinName = "",
    [switch]$CheckOnly,
    [switch]$Isolated,
    [switch]$Production,
    [switch]$Headless,
    [ValidateSet("current", "previous")]
    [string]$Which = "current"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $env:LOCALAPPDATA "ms-playwright"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$script:Utf8 = New-Object System.Text.UTF8Encoding $false
$Python = "C:\Users\Dream\AppData\Local\Programs\Python\Python314\python.exe"
if (-not (Test-Path $Python)) { throw "固定 Python 解释器不存在: $Python" }

if (-not $PinName) {
    $pointer = if ($Which -eq "previous") { "PREVIOUS_PIN.txt" } else { "CURRENT_PIN.txt" }
    $current = Join-Path $ProjectRoot ".wechat-mp-data\releases\$pointer"
    if (-not (Test-Path $current)) { throw "缺少 $pointer，先运行 prepare_prod_pin.ps1" }
    $PinName = (Get-Content $current -Raw).Trim()
}
$ReleaseRoot = Join-Path $ProjectRoot ".wechat-mp-data\releases\$PinName"
$PinSrc = Join-Path $ReleaseRoot "src"
if (-not (Test-Path (Join-Path $PinSrc "wechat_mp_publisher\cli.py"))) {
    throw "钉住的生产代码不存在: $PinSrc"
}

$env:WECHAT_PINNED_SRC = $PinSrc
$env:WECHAT_PINNED_RELEASE = $ReleaseRoot
$env:PYTHONPATH = "$PinSrc;D:\Project\python"
Remove-Item Env:PYTHONHOME -ErrorAction SilentlyContinue

$LogDir = Join-Path $ProjectRoot ".wechat-mp-data\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$LogFile = Join-Path $LogDir ("pinned_" + $Stamp + ".log")
[System.IO.File]::WriteAllText($LogFile, "", $script:Utf8)

function Write-Log([string]$Message) {
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    [System.IO.File]::AppendAllText($LogFile, $line + [Environment]::NewLine, $script:Utf8)
    Write-Host $line
}

function ConvertTo-NativeArgument([string]$Value) {
    if ($null -eq $Value) { return '""' }
    if ($Value -eq "") { return '""' }
    if ($Value -notmatch '[\s"]') { return $Value }
    $escaped = [regex]::Replace($Value, '(\\*)"', '$1$1\"')
    $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
    return '"' + $escaped + '"'
}

function Invoke-Pinned {
    param(
        [string[]]$ArgumentList,
        [string]$Stage
    )
    $started = Get-Date
    $argText = ($ArgumentList | ForEach-Object { ConvertTo-NativeArgument $_ }) -join " "
    Write-Log ("BEGIN {0} cmd={1} {2}" -f $Stage, $Python, ($ArgumentList -join " "))
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Python
    $psi.Arguments = $argText
    $psi.WorkingDirectory = $ProjectRoot
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    $psi.StandardOutputEncoding = $script:Utf8
    $psi.StandardErrorEncoding = $script:Utf8
    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    [void]$proc.Start()
    # Read stdout and stderr together. Sequential ReadToEnd can fill the other pipe and hang.
    $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
    $stderrTask = $proc.StandardError.ReadToEndAsync()
    $proc.WaitForExit()
    $stdoutText = $stdoutTask.GetAwaiter().GetResult()
    $stderrText = $stderrTask.GetAwaiter().GetResult()
    $exitCode = $proc.ExitCode
    $proc.Dispose()
    if ($stdoutText) { [System.IO.File]::AppendAllText($LogFile, $stdoutText, $script:Utf8) }
    if ($stderrText) { [System.IO.File]::AppendAllText($LogFile, $stderrText, $script:Utf8) }
    $elapsed = [Math]::Round(((Get-Date) - $started).TotalSeconds, 2)
    Write-Log ("END {0} exit={1} elapsed={2}s" -f $Stage, $exitCode, $elapsed)
    return [pscustomobject]@{ ExitCode = $exitCode; StdOut = $stdoutText; StdErr = $stderrText }
}

function Clear-ProxyEnv {
    foreach ($k in @("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy")) {
        Remove-Item -Path "Env:$k" -ErrorAction SilentlyContinue
    }
}

function Enable-LocalProxyForGoogle {
    Clear-ProxyEnv
    foreach ($p in @(7897, 7890, 10809, 7891, 1080)) {
        try {
            $ok = Test-NetConnection -ComputerName 127.0.0.1 -Port $p -WarningAction SilentlyContinue
            if ($ok.TcpTestSucceeded) {
                $proxy = "http://127.0.0.1:$p"
                $env:HTTP_PROXY = $proxy
                $env:HTTPS_PROXY = $proxy
                Write-Log "Google sync proxy=$proxy"
                return
            }
        } catch {}
    }
    Write-Log "WARN: 未检测到本地代理端口，sync 可能连不上 Google"
}

$probe = Invoke-Pinned -Stage "import-check" -ArgumentList @(
    "-c",
    "import wechat_mp_publisher, pathlib, publisher_store; p=pathlib.Path(wechat_mp_publisher.__file__).resolve(); print(p); print(pathlib.Path(publisher_store.__file__).resolve()); from wechat_mp_publisher.core.paths import default_data_dir; print(default_data_dir()); from wechat_mp_publisher.core.storage import db_path; print(db_path())"
)
if ($probe.ExitCode -ne 0) {
    Write-Log "ERROR: 钉住版本导入失败，拒绝回退到开发工作区"
    exit $probe.ExitCode
}
$probeLines = @(($probe.StdOut -split "(\r\n|\n)") | Where-Object { $_ -and $_ -notmatch '^(\r\n|\n)$' })
$importPath = $probeLines[0]
$storePath = $probeLines[1]
$pinPrefix = (Resolve-Path $PinSrc).Path
if (-not $importPath.StartsWith($pinPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
    Write-Log "ERROR: 实际导入路径不是钉住目录: $importPath"
    exit 2
}
if ($storePath -notlike "D:\Project\python\publisher_store\*") {
    Write-Log "ERROR: publisher_store 不是生产共用实现: $storePath"
    exit 2
}
Write-Log "PINNED_RELEASE=$ReleaseRoot"
Write-Log "IMPORT=$importPath"
Write-Log "LOG=$LogFile"

if ($CheckOnly) {
    Write-Log "CheckOnly ok"
    exit 0
}

$useIsolated = -not $Production
if ($Isolated) { $useIsolated = $true }
if ($Production -and $Isolated) { throw "不能同时指定 Isolated 和 Production" }

if ($useIsolated) {
    $runtime = Join-Path $ProjectRoot ".wechat-mp-data\phase7_deploy\isolated_run"
    New-Item -ItemType Directory -Force -Path $runtime | Out-Null
    $isoDb = Join-Path $runtime "publisher.db"
    $copy = Invoke-Pinned -Stage "copy-db" -ArgumentList @(
        "-c",
        "from pathlib import Path; from wechat_mp_publisher.core.analytics.isolated_live import copy_production_db; copy_production_db(Path(r'$isoDb'))"
    )
    if ($copy.ExitCode -ne 0) { exit $copy.ExitCode }
    $env:PUBLISHER_DB = $isoDb
    $env:WECHAT_RUNTIME_DIR = $runtime
    $env:WECHAT_DOWNLOADS_DIR = Join-Path $runtime "downloads"
    $env:WECHAT_SHADOW_HOME = Join-Path $runtime "shadow5"
    $env:WECHAT_WAITING_DIR = Join-Path $runtime "waiting"
    $env:WECHAT_REVENUE_STATE_DIR = Join-Path $runtime "phase7"
    $env:SPREADSHEET_ID = "1r9nE3ThqD4XHYodv_CfbDL9ZOicDwLrRLgKEaiSjA9I"
    $shadowSrc = Join-Path $ProjectRoot ".wechat-mp-data\shadow5"
    $shadowDst = $env:WECHAT_SHADOW_HOME
    New-Item -ItemType Directory -Force -Path $shadowDst | Out-Null
    foreach ($name in @("ledger.json", "trend_state.json")) {
        $src = Join-Path $shadowSrc $name
        if (Test-Path $src) { Copy-Item -Force $src (Join-Path $shadowDst $name) }
    }
    $prevDay = (Get-Date).AddDays(-1).ToString("yyyy-MM-dd")
    $prevSrc = Join-Path $shadowSrc $prevDay
    if (Test-Path $prevSrc) { Copy-Item -Recurse -Force $prevSrc (Join-Path $shadowDst $prevDay) }
    $isoLedger = Join-Path $shadowDst "ledger.json"
    if (Test-Path $isoLedger) {
        $ledgerFix = Invoke-Pinned -Stage "isolated-ledger" -ArgumentList @(
            "-c",
            "import json; from datetime import date, timedelta; from pathlib import Path; p=Path(r'$isoLedger'); d=json.loads(p.read_text(encoding='utf8')); today=date.today().isoformat(); d.__setitem__('last', (date.today()-timedelta(days=1)).isoformat()) if d.get('last')==today else None; p.write_text(json.dumps(d, ensure_ascii=False), encoding='utf8'); print(d.get('last'))"
        )
        if ($ledgerFix.ExitCode -ne 0) { exit $ledgerFix.ExitCode }
    }
    Write-Log "ISOLATED db=$isoDb runtime=$runtime sheets=$($env:SPREADSHEET_ID)"
} else {
    if ($env:WECHAT_PHASE6_ALLOW_PRODUCTION -ne "1") {
        Write-Log "ERROR: 生产执行需要 WECHAT_PHASE6_ALLOW_PRODUCTION=1，本轮拒绝写入生产"
        exit 3
    }
    $env:PUBLISHER_DB = "C:\Users\Dream\.publisher\publisher.db"
    Write-Log "PRODUCTION db=$($env:PUBLISHER_DB)"
}

$cliHasV2 = Select-String -Path (Join-Path $PinSrc "wechat_mp_publisher\cli.py") -Pattern 'stats-run-v2' -Quiet
$failed = 0

Clear-ProxyEnv
$env:NO_PROXY = "*"
$env:no_proxy = "*"

$runId = Get-Date -Format "yyyyMMdd_HHmmss"
if ($cliHasV2) {
    $env:WECHAT_SHADOW_V2 = "1"
    $runArgs = @("-m", "wechat_mp_publisher.cli", "stats-run-v2", "--run-id", $runId, "--article-days", "7")
    if ($Headless) { $runArgs += "--headless" }
    Write-Log "FLOW=v2 inventory+trend+validate+freeze+legacy7d"
    $collect = Invoke-Pinned -Stage "unified-collect" -ArgumentList $runArgs
    if ($collect.ExitCode -ne 0) { $failed = 1 }
    $runDir = if ($env:WECHAT_RUNTIME_DIR) {
        Join-Path $env:WECHAT_RUNTIME_DIR ("runs\" + $runId)
    } else {
        Join-Path $ProjectRoot (".wechat-mp-data\runs\" + $runId)
    }
    if (Test-Path (Join-Path $runDir "manifest.json")) {
        $env:WECHAT_BASE_INPUTS = $runDir
        Write-Log "BASE_INPUTS=$runDir"
    }
} else {
    Write-Log "FLOW=previous-legacy scrape"
    $scrapeArgs = @("-m", "wechat_mp_publisher.cli", "stats-scrape", "--days", "7", "--mode", "all")
    if ($Headless) { $scrapeArgs += "--headless" }
    $collect = Invoke-Pinned -Stage "legacy-scrape" -ArgumentList $scrapeArgs
    if ($collect.ExitCode -ne 0) { $failed = 1 }
}

if (-not $useIsolated) {
    Enable-LocalProxyForGoogle
    $clsBefore = Invoke-Pinned -Stage "classification-sync-before" -ArgumentList @("-m", "wechat_mp_publisher.cli", "classification-sync", "--apply")
    if ($clsBefore.ExitCode -ne 0) { $failed = 1 }
    Clear-ProxyEnv
    $env:NO_PROXY = "*"
    $env:no_proxy = "*"
}

Enable-LocalProxyForGoogle
$sync = Invoke-Pinned -Stage "sync" -ArgumentList @("-m", "wechat_mp_publisher.cli", "sync")
if ($sync.ExitCode -ne 0) { $failed = 1 }
if (-not $useIsolated) {
    $clsAfter = Invoke-Pinned -Stage "classification-sync-after" -ArgumentList @("-m", "wechat_mp_publisher.cli", "classification-sync", "--apply")
    if ($clsAfter.ExitCode -ne 0) { $failed = 1 }
}
$verify = Invoke-Pinned -Stage "verify" -ArgumentList @("-m", "wechat_mp_publisher.cli", "verify")
if ($verify.ExitCode -ne 0) { $failed = 1 }

$shadowHome = if ($env:WECHAT_SHADOW_HOME) { $env:WECHAT_SHADOW_HOME } else { Join-Path $ProjectRoot ".wechat-mp-data\shadow5" }
$shadowLedger = Join-Path $shadowHome "ledger.json"
if (Test-Path $shadowLedger) {
    $day = Get-Date -Format "yyyy-MM-dd"
    $shadowDay = Join-Path $shadowHome $day
    New-Item -ItemType Directory -Force -Path $shadowDay | Out-Null
    $shadowPlan = Join-Path $shadowDay "plan.json"
    $v2Plan = if ($env:WECHAT_RUNTIME_DIR) {
        Join-Path $env:WECHAT_RUNTIME_DIR ("shadow_v2\" + $day + "\plan.json")
    } else {
        Join-Path $ProjectRoot (".wechat-mp-data\shadow_v2\" + $day + "\plan.json")
    }
    if (-not (Test-Path $shadowPlan) -and (Test-Path $v2Plan)) {
        Copy-Item -Force $v2Plan $shadowPlan
        Write-Log "SHADOW_PLAN_REUSED=$v2Plan"
    } elseif (-not (Test-Path $shadowPlan)) {
        $freeze = Invoke-Pinned -Stage "shadow-freeze" -ArgumentList @("-m", "wechat_mp_publisher.core.analytics.shadow_run", "freeze")
        if ($freeze.ExitCode -ne 0) { Write-Log "Shadow freeze failed" }
    } else {
        Write-Log "SHADOW_PLAN_KEEP=$shadowPlan"
    }
    foreach ($phase in @("check", "observe", "sync")) {
        $codes = if ($phase -eq "observe") { @("--codes", ("{0},{1},{2}" -f $collect.ExitCode, $sync.ExitCode, $verify.ExitCode)) } else { @() }
        $shadow = Invoke-Pinned -Stage ("shadow-" + $phase) -ArgumentList (@("-m", "wechat_mp_publisher.core.analytics.shadow_run", $phase) + $codes)
        if ($shadow.ExitCode -ne 0) {
            Write-Log ("Shadow {0} failed" -f $phase)
        }
    }
    $report = Join-Path $shadowDay "日报.md"
    if (Test-Path $report) { Write-Log "DAILY_REPORT=$report" } else { Write-Log "WARN: 未生成 Shadow 日报" }
}

Clear-ProxyEnv
if ($failed -ne 0) {
    Write-Log "DONE with errors"
    exit 1
}
Write-Log "DONE ok"
exit 0
