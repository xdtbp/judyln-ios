#!/bin/bash
F=/root/dipper-xnu/work/hackios/userland/src/inject.c
echo "=== begin_update / render_update / finish_update 打印与门控 ==="
grep -n "begin_update ->\|render_update ->\|finish_update(" "$F" | head -20
echo
echo "=== 上下文（是否每帧都打 / 计数）==="
N=$(grep -n "begin_update ->" "$F" | head -1 | cut -d: -f1)
sed -n "$((N-30)),$((N+15))p" "$F"
