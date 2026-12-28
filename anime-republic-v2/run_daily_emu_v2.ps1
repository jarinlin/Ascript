param(
    [string]$AdbPath = "",
    [string]$Device = "127.0.0.1:16384",
    [string]$MuMuManagerPath = "",
    [string]$MuMuMainPath = "",
    [string]$ModelName = "anime_republic_v2",
    [string]$AppPackage = "com.sdmnfowa.soad.p1",
    [int]$Port = 9096,
    [switch]$SkipPush,
    [switch]$PushOnly,
    [switch]$NoHide
)

# 动漫共和国 v2（防检测与兼容增强版）MuMu 12 推送与运行脚本
# 独立使用模型目录 /storage/emulated/0/airscript/model/anime_republic_v2/，不与原版 anime_republic 冲突。
# 必须以 UTF-8 with BOM 保存，兼容 Windows PowerShell 5.1。

$ErrorActionPreference = "Continue"
$logFile = Join-Path $PSScriptRoot "schedule_v2.log"
$remoteDir = "/storage/emulated/0/airscript/model/$ModelName"
$runLog = "$remoteDir/run.log"
$base = "http://127.0.0.1:$Port"

function Write-Log($msg) {
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $msg
    Add-Content -Path $logFile -Value $line -Encoding UTF8
    Write-Output $line
}

function Get-MuMuDirs {
    $dirs = New-Object System.Collections.Generic.List[string]
    $rel = @(
        "Program Files\Netease\MuMu Player 12\nx_main",
        "Program Files (x86)\Netease\MuMu Player 12\nx_main",
        "Program Files\Netease\MuMuPlayer-12.0\nx_main",
        "Program Files (x86)\Netease\MuMuPlayer-12.0\nx_main",
        "Program Files\MuMu Player 12\nx_main",
        "Netease\MuMu Player 12\nx_main",
        "MuMu Player 12\nx_main"
    )
    $drives = @()
    try { $drives = Get-PSDrive -PSProvider FileSystem -ErrorAction SilentlyContinue | Where-Object { $_.Root -match '^[A-Za-z]:\\$' } | ForEach-Object { $_.Root } } catch { }
    if (-not $drives -or $drives.Count -eq 0) { $drives = @("C:\", "D:\") }
    foreach ($d in $drives) {
        foreach ($r in $rel) { $dirs.Add((Join-Path $d $r)) }
    }
    foreach ($exe in @("MuMuManager.exe", "MuMuNxMain.exe")) {
        try {
            $cmd = Get-Command $exe -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($cmd -and $cmd.Source) { $dirs.Add((Split-Path -Parent $cmd.Source)) }
        } catch { }
    }
    return ($dirs | Where-Object { $_ } | Select-Object -Unique)
}

function Find-MuMuExe([string]$explicit, [string]$exeName, $dirs) {
    if ($explicit -and (Test-Path -LiteralPath $explicit)) { return $explicit }
    foreach ($d in $dirs) {
        $p = Join-Path $d $exeName
        if (Test-Path -LiteralPath $p) { return $p }
    }
    return ""
}

function Find-Adb([string]$explicit, $dirs) {
    if ($explicit -and (Test-Path -LiteralPath $explicit)) { return $explicit }
    foreach ($d in $dirs) {
        $p = Join-Path $d "adb.exe"
        if (Test-Path -LiteralPath $p) { return $p }
    }
    try {
        $cmd = Get-Command adb -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cmd -and $cmd.Source -and (Test-Path -LiteralPath $cmd.Source)) { return $cmd.Source }
    } catch { }
    if ($env:LOCALAPPDATA) {
        $p = Join-Path $env:LOCALAPPDATA "Android\Sdk\platform-tools\adb.exe"
        if (Test-Path -LiteralPath $p) { return $p }
    }
    return ""
}

$mumuDirs = @(Get-MuMuDirs)
$mumuMgr = Find-MuMuExe $MuMuManagerPath "MuMuManager.exe" $mumuDirs
$mumuMain = Find-MuMuExe $MuMuMainPath "MuMuNxMain.exe" $mumuDirs
$adb = Find-Adb $AdbPath $mumuDirs
$dev = $Device

if (-not $adb) {
    Write-Log "ERROR: 未找到 adb.exe，退出"
    exit 1
}

function Invoke-LocalApi([string]$url, [int]$timeoutSec = 10) {
    $tmp = [IO.Path]::GetTempFileName()
    $http = (& curl.exe -sS --noproxy "*" -m $timeoutSec -o $tmp -w "%{http_code}" $url 2>$null)
    $body = ""
    if (Test-Path $tmp) {
        try { $body = [IO.File]::ReadAllText($tmp, [Text.Encoding]::UTF8) } catch { $body = "" }
        Remove-Item $tmp -Force -ErrorAction SilentlyContinue
    }
    if ($http -is [array]) { $http = $http -join "" }
    return @{ Http = ("$http").Trim(); Body = ("$body").Trim() }
}

function Hide-Mumu {
    if ($NoHide) { return }
    if ($mumuMgr -and (Test-Path -LiteralPath $mumuMgr)) {
        & $mumuMgr control -v 0 hide_window 2>&1 | Out-Null
        Write-Log "已将 MuMu 12 窗口隐藏到托盘"
    }
}

function Start-AScriptApp {
    & $adb -s $dev shell monkey -p com.aojoy.airscript -c android.intent.category.LAUNCHER 1 2>&1 | Out-Null
}

function Test-AScriptReady {
    for ($i = 0; $i -lt 10; $i++) {
        $r = Invoke-LocalApi "$base/" 3
        if ($r.Http -eq "200") { return $true }
        if ($i -eq 0) {
            Write-Log ("AScript " + $Port + " 未响应 (HTTP " + $r.Http + ")，重做端口转发并拉起 AScript...")
            & $adb -s $dev forward "tcp:$Port" "tcp:$Port" 2>&1 | Out-Null
            Start-AScriptApp
        }
        Start-Sleep -Seconds 3
    }
    return $false
}

function Get-FreshStart([string]$minTimestamp) {
    $lines = (& $adb -s $dev shell "grep '=== START' $runLog" 2>&1) | ForEach-Object { "$_".Trim() }
    foreach ($l in $lines) {
        if ($l -match '=== START (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ===') {
            if ($Matches[1] -ge $minTimestamp) { return $l }
        }
    }
    return $null
}

Write-Log "=== v2 模拟器部署与运行启动 (Model=$ModelName) ==="
Write-Log ("使用 adb: " + $adb)

# 1. 连接模拟器
& $adb connect $dev 2>&1 | Out-Null
$state = (& $adb -s $dev get-state 2>&1) -join ""
# get-state 在设备不存在时返回 error: device ... not found，其中也含 "device"，必须精确等于 device 才算已连接
if ($state.Trim() -ne "device") {
    Write-Log "模拟器未就绪，尝试启动 MuMu 12..."
    if ($mumuMgr -and (Test-Path -LiteralPath $mumuMgr)) {
        Start-Process -FilePath $mumuMgr -ArgumentList "api -v 0 launch_player" -WindowStyle Hidden
    } elseif ($mumuMain -and (Test-Path -LiteralPath $mumuMain)) {
        Start-Process -FilePath $mumuMain
    }
    $ready = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 4
        & $adb connect $dev 2>&1 | Out-Null
        $boot = (& $adb -s $dev shell getprop sys.boot_completed 2>&1) -join ""
        if ($boot.Trim() -eq "1") { $ready = $true; break }
    }
    if (-not $ready) {
        Write-Log "ERROR: 等待 MuMu 12 启动超时，退出"
        exit 1
    }
    Start-Sleep -Seconds 8
    Write-Log "MuMu 12 已启动就绪"
} else {
    Write-Log "模拟器 ADB 已连接"
}

# 2. 推送 v2 模型文件到独立目录（不覆盖原版 anime_republic）
if (-not $SkipPush) {
    & $adb -s $dev shell "mkdir -p $remoteDir" 2>&1 | Out-Null
    $filesToPush = @("build.as", "config.py", "humanize.py", "compat.py", "__init__.py", "README.md")
    if (Test-Path -LiteralPath (Join-Path $PSScriptRoot "local_config.py")) {
        $filesToPush += "local_config.py"
    }
    # 本机配置 local_config.py 决定 60 分钟看番开关与 TG 通知；v2 目录没有时从原版模拟器配置目录补齐，仍缺失则直接失败，避免静默跳过看番/不发 TG
    $localCfg = Join-Path $PSScriptRoot "local_config.py"
    if (-not (Test-Path -LiteralPath $localCfg)) {
        $fallbackCfg = "K:\desk\anime-republic-ascript\local_config.py"
        if (Test-Path -LiteralPath $fallbackCfg) {
            Copy-Item -LiteralPath $fallbackCfg -Destination $localCfg -Force
            Write-Log "v2 目录缺少 local_config.py，已从 K:\desk\anime-republic-ascript 复制"
        }
    }
    if (-not (Test-Path -LiteralPath $localCfg)) {
        Write-Log "ERROR: 缺少 local_config.py（60 分钟看番开关与 TG 通知配置），退出"
        exit 1
    }
    if ($filesToPush -notcontains "local_config.py") { $filesToPush += "local_config.py" }
    foreach ($f in $filesToPush) {
        $localPath = Join-Path $PSScriptRoot $f
        if (-not (Test-Path -LiteralPath $localPath)) {
            Write-Log ("ERROR: 本地文件缺失，无法推送: " + $f)
            exit 1
        }
        & $adb -s $dev push $localPath "$remoteDir/$f" 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Log ("ERROR: 推送文件失败: " + $f)
            exit 1
        }
    }
    # 推送后核对模拟器上确实存在 local_config.py
    $remoteCfg = ((& $adb -s $dev shell "ls $remoteDir/local_config.py" 2>&1) -join "").Trim()
    if ($remoteCfg -notmatch "local_config\.py$" -or $remoteCfg -match "No such") {
        Write-Log ("ERROR: 模拟器上未找到 " + $remoteDir + "/local_config.py: " + $remoteCfg)
        exit 1
    }
    # 清理旧 __pycache__ 避免 AScript 加载过期的 .pyc
    & $adb -s $dev shell "rm -rf $remoteDir/__pycache__" 2>&1 | Out-Null
    Write-Log ("已推送 v2 文件到 " + $remoteDir + ": " + ($filesToPush -join ", "))
}

# 隐藏模拟器窗口到后台托盘（与原版一致，不弹窗打扰）
Hide-Mumu

if ($PushOnly) {
    Write-Log "PushOnly 模式完成，退出"
    exit 0
}

# 3. 转发 AScript 端口并确认就绪
& $adb -s $dev forward "tcp:$Port" "tcp:$Port" 2>&1 | Out-Null
if (-not (Test-AScriptReady)) {
    Write-Log "ERROR: AScript HTTP 服务未就绪，退出"
    exit 1
}
Write-Log "AScript HTTP 服务已就绪"

# 3.5 兜底：触发前先强制停止目标 App，避免前一天异常中断残留的隔夜进程/缓存页面（与原版一致）
& $adb -s $dev shell am force-stop $AppPackage 2>&1 | Out-Null
Write-Log "已强制停止动漫共和国（冷启动，避免隔夜缓存页面）"
Start-Sleep -Seconds 1

# 4. 触发 v2 脚本运行
$minStartTs = (Get-Date).AddSeconds(-15).ToString("yyyy-MM-dd HH:mm:ss")
$triggered = $false
for ($attempt = 1; $attempt -le 4; $attempt++) {
    $r = Invoke-LocalApi "$base/api/model/run?name=$ModelName" 15
    Write-Log ("第 $attempt 次触发: HTTP " + $r.Http + " 响应: " + $r.Body)
    if ($r.Http -eq "200" -and $r.Body -match '"code"\s*:\s*1\b') {
        $triggered = $true
        break
    }
    if ($attempt -ge 4) { break }
    Write-Log "触发未成功，准备恢复后重试..."
    if ($attempt -ge 2) {
        $s = Invoke-LocalApi "$base/api/model/stop" 10
        Write-Log ("调用 /api/model/stop: HTTP " + $s.Http + " 响应: " + $s.Body)
        Start-Sleep -Seconds 3
    }
    & $adb connect $dev 2>&1 | Out-Null
    & $adb -s $dev forward --remove "tcp:$Port" 2>&1 | Out-Null
    & $adb -s $dev forward "tcp:$Port" "tcp:$Port" 2>&1 | Out-Null
    Start-AScriptApp
    Start-Sleep -Seconds 5
    [void](Test-AScriptReady)
}

if (-not $triggered) {
    Write-Log "ERROR: 多次触发均失败，退出"
    Hide-Mumu
    exit 1
}

# 5. 校验 run.log 出现本次启动记录
$started = $null
for ($i = 0; $i -lt 6; $i++) {
    Start-Sleep -Seconds 5
    $started = Get-FreshStart $minStartTs
    if ($started) { break }
}
Hide-Mumu
if ($started) {
    Write-Log ("确认 v2 脚本已启动: run.log 出现 " + $started)
    Write-Log "=== v2 启动完成 ==="
    exit 0
} else {
    Write-Log "ERROR: 触发返回成功，但 run.log 在 30 秒内未出现本次 START 记录"
    exit 2
}
