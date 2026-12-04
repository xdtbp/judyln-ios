#!/bin/bash
F=/root/hackios/userland/system.apfs
echo "=== system.apfs 大小 ==="
ls -la "$F"
echo
echo "=== 是否含 RedwoodMetal / Extensions ==="
7z l "$F" 2>/dev/null | grep -iE "RedwoodMetal|Extensions" | head -12
echo "计数:"
7z l "$F" 2>/dev/null | grep -c "Extensions"
echo
echo "=== 系统镜像里 redwood 挂载点顶层 ==="
7z l "$F" 2>/dev/null | grep -E "redwood" | head -8
