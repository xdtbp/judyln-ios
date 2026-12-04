#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== 内核 machine_routines.c 975-1030 ==="
sed -n '975,1030p' "$SRC/osfmk/arm64/machine_routines.c"
echo
echo "=== 内核 cpu.c 975-1000（拓扑打印） ==="
sed -n '975,1000p' "$SRC/osfmk/arm64/cpu.c"
echo
echo "=== loader.c: compose_live_log / log_of_hung_kernel ==="
cd /root/dipper-xnu/work/hackios || exit 1
grep -n "compose_live_log\|log_of_hung_kernel\|log_staged_to_disk" xnuloader/loader.c | head -20
