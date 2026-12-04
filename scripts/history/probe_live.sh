#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$SRC" || exit 1
echo "=== loader_return.c 180-240（loader_live 结构） ==="
sed -n '180,240p' osfmk/arm64/loader_return.c
echo
echo "=== loader_return.c 500-620（心跳与日志写入） ==="
sed -n '500,620p' osfmk/arm64/loader_return.c
echo
echo "=== 谁调用心跳函数 ==="
grep -n "HV_WDT_PET_SECONDS\|loader_live\|loader_log_printf\|log_printf\|kern_log" osfmk/arm64/loader_return.c | head -40
