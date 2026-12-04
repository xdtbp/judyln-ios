#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== psci_smp.c 全文结构 ==="
grep -n "^[a-z].*(\|^static.*(\|answers 0\|PSCI\|cpu_on\|ml_start\|start_cpu" $X/osfmk/arm64/psci_smp.c | head -40
echo
echo "=== 谁调用 psci / 二级核启动 ==="
grep -rn "psci_cpu_on\|arm64_cpu_start\|ml_start_cpu\|cpu_start(" $X/osfmk/arm64/*.c $X/osfmk/arm64/*.cpp 2>/dev/null | head -20
echo
echo "=== 启动二级核的循环（machine_startup / cpu_init） ==="
grep -rn "for (.*cpunum\|ml_start_cpu\|processor_start\|cpu_bringup" $X/osfmk/arm64/machine_routines.c $X/osfmk/kern/startup.c $X/osfmk/kern/processor.c 2>/dev/null | head -25
