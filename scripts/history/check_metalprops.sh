#!/bin/bash
U=/root/dipper-xnu/work/hackios/userland
echo "=== rc.ios.metal 全文 ==="
cat "$U/rc.ios.metal" 2>/dev/null
echo
echo "=== build.sh 里 rc.* 如何安装/执行 ==="
grep -nE "rc\.ios|rc\.jobs|rc\.d|/redwood/rc|rc\.sh" "$U/build.sh" | head -20
echo
echo "=== metal_props.c 用法（main/argv）==="
sed -n '1,60p' "$U/src/metal_props.c"
echo "..."
grep -nE "argv|show|set|usage" "$U/src/metal_props.c" | head -20
echo
echo "=== rootx 里是否有 rc 目录/脚本 ==="
ls -la /root/sda-boot/rootx/ 2>/dev/null | head -20
