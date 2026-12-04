#!/bin/bash
L=/root/dipper-xnu/work/hackios/xnuloader/loader.c
echo "=== verbose 的解析 ==="
grep -n 'verbose' "$L" | head -12
echo
echo "=== 上下文（-v 判断）==="
N=$(grep -n 'verbose ?' "$L" | head -1 | cut -d: -f1)
sed -n "$((N-14)),$((N+6))p" "$L"
