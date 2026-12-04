#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== PE_cpu_start 赋值点 ==="
grep -rn "PE_cpu_start" $X/osfmk/ $X/pexpert/ 2>/dev/null | head -20
echo
echo "=== psci_smp_init 全文 ==="
sed -n '110,155p' $X/osfmk/arm64/psci_smp.c
echo
echo "=== 谁调用 psci_smp_init ==="
grep -rn "psci_smp_init\|psci_smp_start_cpu" $X/osfmk/ 2>/dev/null | head
echo
echo "=== cpu_start 890-980 ==="
sed -n '890,980p' $X/osfmk/arm64/cpu.c
