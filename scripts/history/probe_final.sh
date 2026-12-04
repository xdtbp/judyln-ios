#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$X" || exit 1

echo "=== MAX_CPUS / ml_set_max_cpus ==="
grep -rn "define MAX_CPUS" osfmk iokit pexpert 2>/dev/null | head -5
grep -rn "ml_set_max_cpus" osfmk/arm64/machine_routines.c | head -5
echo
echo "=== RedwoodGPU.cpp 240-275（等 fence + 恢复）==="
sed -n '236,275p' iokit/Kernel/RedwoodGPU.cpp
echo
echo "=== RedwoodGPU.cpp 1125-1150（环满 + 恢复）==="
sed -n '1125,1150p' iokit/Kernel/RedwoodGPU.cpp
echo
echo "=== redwood_gpu_recover -> mi8 分派 ==="
sed -n '3755,3780p' bsd/dev/redwood_adreno.c
