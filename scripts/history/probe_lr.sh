#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$SRC" || exit 1
echo "=== loader_return.c 30-140（日志缓冲实现） ==="
sed -n '30,140p' osfmk/arm64/loader_return.c
echo
echo "=== loader_return.c 头部 include 区 1-30 ==="
sed -n '1,30p' osfmk/arm64/loader_return.c
