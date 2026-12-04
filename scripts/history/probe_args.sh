#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
E=userland/src/eagl.c

echo "==================== 1. eagl 从哪里读 boot-args ===================="
grep -n "bootargs\|boot-arg\|sysctlbyname\|PE_parse\|arguments =" $E | head -20
echo "---- 上下文 ----"
N=$(grep -n "arguments = \|sysctlbyname(\"kern.bootargs\"" $E | head -1 | cut -d: -f1)
[ -n "$N" ] && sed -n "$((N-12)),$((N+14))p" $E

echo
echo "==================== 2. glslow 的实现与限额 ===================="
grep -n "glslow\|slow_us\|slowest" $E | head -20
