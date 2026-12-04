#!/bin/bash
F=/root/dipper-xnu/work/hackios/userland/src/redwoodmetal.m
echo "=== metal_profile 解析 ==="
grep -n "metal_profile" "$F" | head -10
echo
echo "=== 上下文 ==="
N=$(grep -n "metal_profile" "$F" | head -1 | cut -d: -f1)
[ -n "$N" ] && sed -n "$((N-14)),$((N+30))p" "$F"
echo
echo "=== featureProfile 实现 ==="
grep -n "featureProfile" "$F" | head -10
