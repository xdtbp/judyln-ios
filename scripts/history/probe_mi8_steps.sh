#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
F="$X/bsd/dev/mi8_adreno.c"
cd "$X" || exit 1

echo "=== step19/20/21 的函数边界 ==="
sed -n '2195,2270p' "$F" | grep -n "^[a-z_]*(\|^static\|^{" | head -20
echo "--- 2242(step19) 起 30 行 ---"
sed -n '2242,2275p' "$F"
echo
echo "=== cp/hw_init 相关函数名 ==="
grep -n "^gpu_[a-z_]*(\|^static.*gpu_[a-z_]*(\|^zap_[a-z_]*(\|^cp_[a-z_]*(" "$F" | head -30
