#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2 || exit 1

echo "==================== 1. 谁让 seed 变大 ===================="
grep -n "seed" iokit/Kernel/MiniIOSurface.cpp | grep -E "\+\+|seed =|\+ 1|= .*seed" | head -20

echo
echo "==================== 2. lockCommon 全文 ===================="
sed -n '/^lockCommon(/,/^}/p' iokit/Kernel/MiniIOSurface.cpp | head -60

echo
echo "==================== 3. keep_flush 统计有没有打印 ===================="
grep -rn "keep_flush" bsd/dev/mi8_adreno.c | head -10
