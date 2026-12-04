#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$SRC" || exit 1
echo "=== 内核 loader_checkpoint 实现 ==="
grep -rn "loader_checkpoint" --include=*.c --include=*.h --include=*.s . 2>/dev/null | head -30
echo
sed -n '/^loader_checkpoint(/,+30p' osfmk/arm64/loader_return.c
echo
echo "=== loader 侧能读到什么 ==="
cd /root/dipper-xnu/work/hackios || exit 1
grep -n "checkpoint\|CTX_" xnuloader/loader.c | grep -i "ctx_\|checkpoint" | head -40
