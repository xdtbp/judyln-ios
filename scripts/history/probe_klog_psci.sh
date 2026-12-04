#!/bin/bash
K=/mnt/g/klog.txt
if [ ! -f "$K" ]; then
  K=/mnt/c/tmp_apfs/klog.txt
  echo "(用本地副本 $K)"
fi
echo "=== 行数 ==="; wc -l "$K"
echo
echo "=== psci / slower core / cpu 相关 ==="
grep -nE "psci|slower core|phys id|joined the scheduler|CPU_ON" "$K" | head -30
echo
echo "=== 前 40 行 ==="
head -40 "$K" | cut -c1-160
echo
echo "=== 出现过的内核自述标记 ==="
grep -nE "bootargs [0-9]+ bytes|feature profile" "$K" | head -10
