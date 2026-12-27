param(
    [string]$AdbPath = "",
    [string]$Device = "127.0.0.1:16384",
    [string]$MuMuManagerPath = "",
    [string]$MuMuMainPath = "",
    [string]$ModelName = "anime_republic",
    [string]$AppPackage = "com.sdmnfowa.soad.p1",
    [int]$Port = 9096
)

# 通用版：不含任何个人路径。所有路径均可通过参数指定，未指定时自动探测。
# 必须以 UTF-8 with BOM 保存，否则 Windows PowerShell 5.1 会按 GBK 解析中文注释。

$ErrorActionPreference = "Continue"
$logFile = Join-Path $PSScriptRoot "schedule.log"
$runLog = "/storage/emulated/0/airscript/model/$ModelName/run.log"
$base = "http://127.0.0.1:$Port"

function Write-Log($msg) {
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $msg
    Add-Content -Path $logFile -Value $line -Encoding UTF8
}

# 收集 MuMu 可能的安装目录（nx_main）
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
    # 注册表卸载信息：InstallLocation / DisplayIcon
    $keys = @(
        "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*",
        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*",
        "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*"
    )
    foreach ($k in $keys) {
        try {
            Get-ItemProperty $k -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -match "MuMu" } | ForEach-Object {
                if ($_.InstallLocation) {
                    $loc = "$($_.InstallLocation)".Trim('"')
                    $dirs.Add($loc)
                    $dirs.Add((Join-Path $loc "nx_main"))
                }
                if ($_.DisplayIcon) {
                    $ico = ("$($_.DisplayIcon)" -replace ',\d+$', '').Trim('"')
                    $parent = Split-Path -Parent $ico -ErrorAction SilentlyContinue
                    if ($parent) {
                        $dirs.Add($parent)
                        $dirs.Add((Join-Path $parent "nx_main"))
                    }
                }
            }
        } catch { }
    }
    # PATH 中的 MuMu 可执行文件所在目录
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
    # 1. 参数值
    if ($explicit -and (Test-Path -LiteralPath $explicit)) { return $explicit }
    # 2. MuMu 目录自带 adb.exe
    foreach ($d in $dirs) {
        $p = Join-Path $d "adb.exe"
        if (Test-Path -LiteralPath $p) { return $p }
    }
    # 3. PATH 里的 adb
    try {
        $cmd = Get-Command adb -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cmd -and $cmd.Source -and (Test-Path -LiteralPath $cmd.Source)) { return $cmd.Source }
    } catch { }
    # 4. Android SDK platform-tools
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
    Write-Log "ERROR: 未找到 adb.exe（参数 / MuMu 目录 / PATH / Android SDK 均未找到），退出"
    exit 1
}

# 本机请求强制不走代理；返回 @{ Http = 状态码; Body = 原始响应 }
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
    if ($mumuMgr -and (Test-Path -LiteralPath $mumuMgr)) {
        & $mumuMgr control -v 0 hide_window 2>&1 | Out-Null
        Write-Log "已将 MuMu 12 窗口隐藏到托盘"
    } else {
        Write-Log "WARN: 未找到 MuMuManager.exe，无法隐藏窗口"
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

Write-Log "=== 定时任务启动 ==="
Write-Log ("使用 adb: " + $adb)

# 1. 检查模拟器 ADB 连接，未连接则启动 MuMu 12
& $adb connect $dev 2>&1 | Out-Null
$state = (& $adb -s $dev get-state 2>&1) -join ""
if ($state -notmatch "device") {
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

# 1.5 隐藏模拟器窗口到后台托盘（不弹窗打扰）
Hide-Mumu

# 2. 转发 AScript 端口
& $adb -s $dev forward "tcp:$Port" "tcp:$Port" 2>&1 | Out-Null

# 3. 检查 AScript 服务是否已就绪
if (-not (Test-AScriptReady)) {
    Write-Log "ERROR: AScript HTTP 服务未就绪，退出"
    exit 1
}
Write-Log "AScript HTTP 服务已就绪"

# 3.5 兜底：触发前先强制停止目标 App，避免前一天异常中断残留的隔夜进程/缓存页面
& $adb -s $dev shell am force-stop $AppPackage 2>&1 | Out-Null
Write-Log "已强制停止动漫共和国（冷启动，避免隔夜缓存页面）"
Start-Sleep -Seconds 1

# 4. 触发脚本（失败自动重试，必要时先停止旧实例 / 重做转发 / 拉起 AScript）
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

# 5. 确认脚本确实开始运行：run.log 出现本次触发后的 START 记录（避免同日重跑误命中旧日志）
$started = $null
for ($i = 0; $i -lt 6; $i++) {
    Start-Sleep -Seconds 5
    $started = Get-FreshStart $minStartTs
    if ($started) { break }
}
Hide-Mumu
if ($started) {
    Write-Log ("确认脚本已启动: run.log 出现 " + $started)
    Write-Log "=== 定时任务完成 ==="
    exit 0
} else {
    Write-Log "ERROR: 触发返回成功，但 run.log 在 30 秒内未出现今天的 START 记录，脚本可能未真正运行"
    exit 2
}
