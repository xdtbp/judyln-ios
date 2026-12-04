#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$SRC" || exit 1
echo "=== pe_init.c: PE_init_platform 里的顺序 ==="
sed -n '393,470p' pexpert/arm/pe_init.c
