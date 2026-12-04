#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp
echo "=== 本文件里的 pexpert / PE_parse_boot_argn ==="
grep -n 'pexpert\|PE_parse_boot_argn' "$F" | head -6
echo
echo "=== TUNABLE 宏定义 ==="
grep -rn 'define TUNABLE' /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/ 2>/dev/null | head -3
echo
echo "=== 我插入位置的上下文（1440-1500）==="
sed -n '1440,1500p' "$F"
