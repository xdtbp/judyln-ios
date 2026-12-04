#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$SRC" || exit 1
echo "=== kernel_live / heartbeat 相关 ==="
grep -rn "kernel_live\|heartbeat" --include=*.c --include=*.cpp --include=*.h --include=*.s . 2>/dev/null | head -40
