#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== arm64 cpu_topology 文件 ==="
ls $X/osfmk/arm64/cpu_topology* $X/osfmk/arm/cpu_topology* 2>&1
echo
echo "=== 谁调用 processor_start（全树，含 arm）==="
grep -rn "processor_start(" $X/osfmk 2>/dev/null | grep -v "processor.c:" | grep -v "processor_start_reason\|processor_start_from_user\|processor_start_thread\|processor_startup" | head
echo
echo "=== cpu_topology_start 定义与调用 ==="
grep -rn "cpu_topology_start" $X/osfmk 2>/dev/null | head
echo
echo "=== ml_processor_register 调用点 ==="
grep -rn "ml_processor_register" $X/osfmk $X/iokit 2>/dev/null | grep -v "machine_routines.h\|ml_processor_register(" | head
echo
echo "=== arm_init.c 里启动二级核 / cpu_bootstrap / smp 相关 ==="
grep -n "processor_start\|cpu_start\|ml_start\|smp\|SMP\|start_cpu\|secondary\|boot_cpu\|cpu_boot" $X/osfmk/arm/arm_init.c | head -30
