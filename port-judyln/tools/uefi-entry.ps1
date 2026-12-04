# =============================================================================
#  判断 LG G7 (judyln) 该用哪条路进 UEFI —— 只读，不刷任何东西
#
#  用法（手机先进 fastboot 模式：关机，按住音量减，插 USB）：
#      powershell -ExecutionPolicy Bypass -File uefi-entry.ps1
#
#  它会读 getvar 的 slot-count / current-slot / unlocked，然后打印
#  适合你这台机器的命令。脚本本身不执行任何写操作。
# =============================================================================

param(
    [string]$Image = (Join-Path $PSScriptRoot "..\out\boot-judyln-sd.img")
)

$ErrorActionPreference = "Continue"

function Find-Fastboot {
    $cands = @(
        "fastboot.exe",
        "D:\Android\Sdk\platform-tools\fastboot.exe",
        "E:\Android_studio_Ex\platform-tools\fastboot.exe",
        "E:\GaoJiZhuShou\fastboot.exe",
        "C:\platform-tools\fastboot.exe"
    )
    foreach ($c in $cands) {
        $cmd = Get-Command $c -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    return $null
}

$fb = Find-Fastboot
if (-not $fb) {
    Write-Host "[X] 没找到 fastboot.exe，把它放到 PATH 里或改脚本里的候选路径。" -ForegroundColor Red
    exit 1
}
Write-Host "fastboot: $fb" -ForegroundColor DarkGray

$dev = & $fb devices 2>&1 | Where-Object { $_ -match "\s+fastboot$" }
if (-not $dev) {
    Write-Host ""
    Write-Host "[!] 没有检测到 fastboot 设备。" -ForegroundColor Yellow
    Write-Host "    进 fastboot 的方法：关机 -> 按住【音量减】-> 插 USB -> 看到屏幕上出现 fastboot 字样"
    Write-Host "    如果插上后没反应，换个 USB 口/换根线，或先装 LG 驱动。"
    exit 2
}
Write-Host "设备: $dev" -ForegroundColor Green

function Get-Var([string]$name) {
    $out = & $fb getvar $name 2>&1
    $line = $out | Select-String -Pattern "$name\s*[:=]\s*(\S+)" | Select-Object -First 1
    if ($line) { return $line.Matches[0].Groups[1].Value }
    return "?"
}

$slotCount = Get-Var "slot-count"
$slot      = Get-Var "current-slot"
$unlocked  = Get-Var "unlocked"

Write-Host ""
Write-Host "===== 设备状态 =====" -ForegroundColor Cyan
Write-Host "  slot-count   : $slotCount"
Write-Host "  current-slot : $slot"
Write-Host "  unlocked     : $unlocked"

$imgOk = Test-Path $Image
Write-Host ""
Write-Host "===== 镜像 =====" -ForegroundColor Cyan
if ($imgOk) {
    $len = (Get-Item $Image).Length
    Write-Host ("  {0}  {1:N0} 字节" -f (Resolve-Path $Image), $len)
} else {
    Write-Host "  [!] 找不到 $Image" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "===== 建议路径 =====" -ForegroundColor Cyan

if ($unlocked -eq "no") {
    Write-Host "  [!] bootloader 显示未解锁，以下命令都会失败。" -ForegroundColor Yellow
    Write-Host "      先解决解锁（judyln 通常要换 V35 ABL），再做这一步。"
    exit 3
}

Write-Host ""
Write-Host "路径 A：完全不写分区（先试这个）" -ForegroundColor Green
Write-Host "    $fb boot `"$Image`""
Write-Host "    - 镜像只载入 RAM，断电即恢复，分区一个字节都不动"
Write-Host "    - 返回 FAILED (remote: 'unknown command') -> ABL 不支持，转路径 B"
Write-Host "    - 返回 FAILED (remote: 'verification fail') -> AVB 拦了，转路径 B"

if ($slotCount -eq "2") {
    $other = if ($slot -eq "a") { "b" } else { "a" }
    Write-Host ""
    Write-Host "路径 B：写到非活动槽 $other，Android 留在槽 $slot 不动" -ForegroundColor Yellow
    Write-Host "    $fb flash boot_$other `"$Image`""
    Write-Host "    $fb --set-active=$other     # 重启即进 UEFI"
    Write-Host "    $fb --set-active=$slot       # 随时切回 Android"
    Write-Host "    - 这是「写一次」的方案，但不动正在用的 boot 分区，回滚只要一条命令"
} else {
    Write-Host ""
    Write-Host "路径 B：这台没读出双槽（slot-count=$slotCount），只能直接刷 boot" -ForegroundColor Yellow
    Write-Host "    $fb fetch boot boot-backup.img     # 先备份"
    Write-Host "    $fb flash boot `"$Image`""
    Write-Host "    - 有 9008 包的话最坏也能救回来"
}

Write-Host ""
Write-Host "提醒：U 盘上的 startup.nsh / sdprobe.nsh 都是 UEFI 应用，" -ForegroundColor DarkGray
Write-Host "      必须先有 UEFI 在跑才能用 —— 它们不能替代上面这两步。" -ForegroundColor DarkGray
