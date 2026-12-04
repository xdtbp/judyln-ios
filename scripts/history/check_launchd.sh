#!/bin/bash
R=/root/sda-boot/rootx
echo "=== rootx/LaunchDaemons 内容 ==="
ls -la "$R/LaunchDaemons/" 2>/dev/null
echo
echo "=== 现有 plist 样板 ==="
for f in "$R"/LaunchDaemons/*.plist; do
  [ -f "$f" ] || continue
  echo "--- $f ---"
  cat "$f"
  break
done
echo
echo "=== init.c 里 LaunchDaemons 处理 ==="
grep -n "LaunchDaemons\|launchd.ios\|plist" /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/redwood_init.c 2>/dev/null | head -10
grep -rn "LaunchDaemons" /root/dipper-xnu/work/hackios/userland/src/*.c 2>/dev/null | head -10
