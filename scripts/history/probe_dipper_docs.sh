#!/bin/bash
D=/root/dipper-xnu
echo "=== docs 目录 ==="
ls $D/docs 2>/dev/null
echo
echo "=== 文档里提到 SMP/核/CPU 的 ==="
grep -rln "SMP\|secondary core\|8 cores\|all eight\|cpu_start" $D/docs $D/*.md 2>/dev/null | head -20
echo
echo "=== patches 目录 ==="
ls $D/patches 2>/dev/null | head -30
