#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
ls -la "$SRC"/BUILD/obj/DEVELOPMENT_ARM64_BCM2837/ | head -20
echo
echo "=== 目标 payload 的 kernel 大小：15508144 ==="
for f in "$SRC"/BUILD/obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837 "$SRC"/BUILD/obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837.link; do
  [ -e "$f" ] && echo "$(stat -c '%s %y' "$f")  $f"
done
echo
echo "=== 工作区 out 里的内核副本 ==="
ls -la /mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/*.macho 2>/dev/null | head -20
