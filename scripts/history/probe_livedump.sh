#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
echo "=== loader.c 1195-1275 (log_of_hung_kernel / compose_live_log) ==="
sed -n '1195,1275p' xnuloader/loader.c
echo
echo "=== kernel_live 结构（loader 侧） ==="
grep -n "struct kernel_live" -A 30 xnuloader/loader.c | head -45
