#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$SRC" || exit 1
F=osfmk/arm/arm_init.c
echo "=== arm_init.c: arm_init() 函数开头 ==="
sed -n '330,400p' "$F"
echo "=== arm_init.c: 520-620 ==="
sed -n '520,620p' "$F"
