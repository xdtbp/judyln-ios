#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
S=userland/src/eagl.c
echo "=== .shared 的赋值点 ==="
grep -n "shared" "$S" | head -40
