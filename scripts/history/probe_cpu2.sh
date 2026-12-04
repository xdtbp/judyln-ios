#!/bin/bash
L=/root/dipper-xnu/work/hackios/xnuloader/loader.c
echo "=== 3445-3515 核枚举 ==="
sed -n '3445,3515p' "$L"
echo
echo "=== xnuloader 目录 ==="
ls /root/dipper-xnu/work/hackios/xnuloader/ 2>/dev/null
echo
echo "=== 找 loader 编译脚本/Makefile ==="
ls /root/dipper-xnu/work/hackios/xnuloader/Makefile /root/dipper-xnu/work/hackios/xnuloader/*.sh 2>/dev/null
grep -rn 'loader.c' /root/dipper-xnu/work/hackios/*.sh /root/dipper-xnu/work/hackios/xnuloader/*.sh 2>/dev/null | head -10
