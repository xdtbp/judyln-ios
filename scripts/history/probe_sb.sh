#!/bin/bash
F=/root/dipper-xnu/work/hackios/userland/src/inject_sb.c
echo "=== 文件存在? ==="
ls -la "$F" 2>&1
echo "=== switcher_wallpaper 上下文 ==="
grep -n -B10 -A20 "switcher_wallpaper" "$F" 2>&1 | head -70
