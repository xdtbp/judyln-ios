#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$SRC" || exit 1
echo "=== psci_smp.c 行数 ==="
wc -l osfmk/arm64/psci_smp.c
echo
echo "=== 关键行 ==="
grep -n "hvc\|smc\|psci-method\|chosen\|CPU_ON\|waiting\|started at\|arrived\|stage\|entry" osfmk/arm64/psci_smp.c | head -60
