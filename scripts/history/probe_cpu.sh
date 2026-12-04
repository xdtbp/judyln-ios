#!/bin/bash
L=/root/dipper-xnu/work/hackios/xnuloader/loader.c
echo "=== cpus / core / mpidr / small_cores 相关 ==="
grep -n 'cpus\|core_shift\|mpidr\|MPIDR\|small_cores\|ncpu\|bootcpu' "$L" | head -50
echo
echo "=== PLAT 结构体里的 core 相关字段 ==="
grep -n 'struct plat' -A 40 "$L" | head -60
