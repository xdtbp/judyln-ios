#!/bin/bash
L=/root/dipper-xnu/work/hackios/xnuloader/loader.c
echo "=== loader 的 psci_call 实现（smc/hvc）==="
grep -n "psci_call\|psci-method\|psci_method\|smc\|hvc\|PSCI_CPU_ON\|PSCI_AFFINITY_INFO" "$L" | head -30
echo
echo "=== psci_call 函数体 ==="
N=$(grep -n "psci_call(" "$L" | head -1 | cut -d: -f1)
sed -n "$((N-5)),$((N+30))p" "$L"
