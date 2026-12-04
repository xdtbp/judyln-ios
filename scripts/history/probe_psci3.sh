#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd $X || exit 1

echo "=== psci_smp_init / conduit ==="
grep -n "psci_smp_init\|psci-method\|conduit\|PSCI_METHOD" osfmk/arm64/psci_smp.c | head -20
echo
echo "=== psci_smp_start_cpu 全文 ==="
awk '/^psci_smp_start_cpu/,/^}/' osfmk/arm64/psci_smp.c | head -120
echo
echo "=== processor.c: processor_start 如何拉起 cpu_start ==="
grep -n "processor_start\|startup_thread\|cpu_start\|processor_startup" osfmk/kern/processor.c | head -25
