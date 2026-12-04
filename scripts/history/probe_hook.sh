#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
K=/mnt/c/tmp_apfs/klog.txt
echo "=== 健康启动：内核日志里 UFS / GPU / 触摸 出现的行号（相对拓扑打印行 235） ==="
grep -nE "ufs|UFS|redwood_ufs|mi8gpu:|sw49410" "$K" | head -12
echo
echo "=== loader_log 写入点（内核侧） ==="
cd "$SRC" || exit 1
grep -rn "loader_log\b\|loader_log_len\|loader_log_ring_at" --include=*.c --include=*.cpp --include=*.h . 2>/dev/null | grep -v "loader_return.c" | head -20
echo
echo "=== PE_init_platform 顺序 ==="
grep -rn "PE_init_platform" --include=*.c --include=*.cpp . 2>/dev/null | head -10
