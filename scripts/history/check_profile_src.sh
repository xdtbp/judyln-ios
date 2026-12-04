#!/bin/bash
U=/root/dipper-xnu/work/hackios/userland
echo "=== 所有 featureProfile 定义 ==="
grep -rn "featureProfile" "$U/src" 2>/dev/null | head
echo
echo "=== 源码里当前 profile 初值 ==="
grep -n -A3 "profile = 1;" "$U/src/redwoodmetal.m" | head -12
echo
echo "=== inject.conf 是否注入 metal 库 ==="
cat /root/sda-boot/rootx/etc/inject.conf
echo
echo "=== 二进制里是否还残留 'profile = 0' 的痕迹（看常量不现实，看源码为准）==="
sed -n '1244,1290p' "$U/src/redwoodmetal.m"
