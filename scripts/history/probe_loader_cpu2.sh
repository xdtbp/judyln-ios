#!/bin/bash
L=/root/dipper-xnu/work/hackios/xnuloader/loader.c
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2

echo "=== loader: psci-method ==="
grep -n "psci-method\|psci_method" "$L" | head -10
echo
echo "=== loader: /cpus 生成 ==="
grep -n "dt_begin(&w, \"cpus\")\|device_type\", \"cpu\"\|reg\", cpu_mpidr\|clock-frequency" "$L" | head -10
echo
echo "=== loader: 核枚举（原版 dipper 逻辑）==="
sed -n '3455,3512p' "$L"
echo
echo "=== l2_access_penalty 来源 ==="
grep -n "l2_access_penalty\|small_cores" "$X/osfmk/arm64/machine_routines.c" | head -12
