#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1

echo "==================== 1. 找 redwood_drm 相关文件 ===================="
find . -maxdepth 6 -name "*redwood*" -not -path "*/node_modules/*" 2>/dev/null | head -20
echo "--- 在 mesa 源码树 ---"
find /root -maxdepth 8 -name "redwood*" -path "*mesa*" 2>/dev/null | head -20

echo
echo "==================== 2. mk-mesa.sh 里 redwood 相关 ===================="
grep -n "redwood\|REDWOOD" tools/mk-mesa.sh | head -30

echo
echo "==================== 3. patch 里 redwood_drm_surface 的定义/声明 ===================="
grep -n "redwood_drm" tools/mesa/freedreno-darwin.patch | head -20
