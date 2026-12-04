#!/bin/bash
K=/mnt/c/tmp_apfs/klog.txt
echo "=== 健康启动：loader 段末尾 + 内核开头（行 195-260） ==="
sed -n '195,260p' "$K" | cut -c1-170
echo
echo "=== 健康启动里是否出现 hang / did not start ==="
grep -nE "THE KERNEL HUNG|did not start|core .* answers|not started" "$K" | head -10
echo
echo "=== 健康启动里 launchd / 用户态起点 ==="
grep -nE "launchd|SpringBoard \[7\]|com.apple.xpc.launchd" "$K" | head -5
