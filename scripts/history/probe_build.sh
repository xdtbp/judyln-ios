#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
echo "=== loader: 核状态检查（'so it is the kernel's to start'） ==="
grep -n "so it is the kernel's to start" xnuloader/loader.c
sed -n '3440,3520p' xnuloader/loader.c
echo
echo "=== 构建脚本 ==="
ls -la xnu-build.sh 2>/dev/null
head -40 xnu-build.sh 2>/dev/null
echo
echo "=== BUILD 目录（增量编译可用吗） ==="
ls -la /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/BUILD/ 2>/dev/null | head -12
ls /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/BUILD/obj 2>/dev/null | head -10
