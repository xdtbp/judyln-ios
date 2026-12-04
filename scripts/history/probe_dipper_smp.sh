#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== SMP: PE_cpu_start 的所有定义/实现 ==="
grep -rn "PE_cpu_start" $X/osfmk $X/iokit $X/pexpert 2>/dev/null | head -20
echo
echo "=== GENERIC_PSCI_SMP 出现处 ==="
grep -rn "GENERIC_PSCI_SMP" $X 2>/dev/null | head -20
echo
echo "=== psci_smp_start_cpu 调用点 ==="
grep -rn "psci_smp_start_cpu" $X 2>/dev/null | head -20
