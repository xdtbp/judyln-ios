#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
S=userland/src/redwoodmetal.m
echo "=== Buffer 的 contents / length 方法 ==="
grep -nE '^\s*-\s*\([^)]*\)\s*(contents|length|mesaBuffer)\b' "$S" | head -20
echo
echo "=== 是否已 import string.h (memcpy/memset) ==="
grep -nE '#include <string.h>|#include <strings.h>|memcpy|memset' "$S" | head -10
echo
echo "=== _MTLCommandEncoder / _MTLResource 基类来源 ==="
grep -nE '_MTLCommandEncoder|_MTLResource|@interface.*_MTL' "$S" | head -10
