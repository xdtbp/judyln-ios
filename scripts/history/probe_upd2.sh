#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== 谁打印 begin_update -> ==="
grep -rn "begin_update ->" $X/iokit $X/bsd 2>/dev/null | head
echo
echo "=== 上下文 ==="
F=$(grep -rln "begin_update ->" $X/iokit $X/bsd 2>/dev/null | head -1)
echo "文件: $F"
N=$(grep -n "begin_update ->" "$F" | head -1 | cut -d: -f1)
sed -n "$((N-25)),$((N+25))p" "$F"
