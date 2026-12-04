#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
echo "=== kernel_mpidr / this_mpidr 的定义与赋值 ==="
grep -n "kernel_mpidr\|this_mpidr" xnuloader/loader.c | head -40
echo
echo "=== SILENCE_SECONDS / OTHER_CPU_HUNG ==="
grep -n "SILENCE_SECONDS\|OTHER_CPU_HUNG\|OTHER_CPU_NOT_STARTED\|kernel_budget" xnuloader/loader.c | head -30
echo
echo "=== 心跳检查处（run_on_other_cpu 内的等待循环） ==="
sed -n '2540,2640p' xnuloader/loader.c
