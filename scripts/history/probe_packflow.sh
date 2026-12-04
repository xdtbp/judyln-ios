#!/bin/bash
echo "=== 找生成 payload 的脚本 ==="
grep -rln "50554E58\|XNUP" /root/dipper-xnu/work/hackios --include=*.py --include=*.sh --include=*.c 2>/dev/null | head -10
echo
echo "=== 内核构建产物 ==="
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
ls -la "$SRC"/BUILD/obj/mach.development.bcm2837* 2>/dev/null
ls -la "$SRC"/BUILD/obj/DEVELOPMENT_ARM64_BCM2837/mach_kernel 2>/dev/null
echo
echo "=== workspace 里造 payload 的脚本 ==="
ls /mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/ 2>/dev/null | head -20
grep -rln "50554E58" /mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/ 2>/dev/null | head -10
