#!/bin/bash
K=/mnt/c/tmp_apfs/klog.txt
echo "=== 健康启动的完整 cmdline ==="
grep -m1 "^cmdline: " "$K" | cut -c1-400
echo
echo "=== 当前 payload 的 cmdline ==="
cat /tmp/pe/cmdline 2>/dev/null || (cd /tmp && python3 /tmp/unpack_now.py >/dev/null && cat /tmp/pe/cmdline)
echo
echo "=== 健康启动：loader 段之后内核第一行之前有没有别的 ==="
sed -n '215,240p' "$K" | cat -A 2>/dev/null | cut -c1-120 | head -30
echo
echo "=== 当前启动：hung 前后的原始行 ==="
sed -n '118,140p' /mnt/c/tmp_apfs/loader-log.txt 2>/dev/null | cut -c1-140
