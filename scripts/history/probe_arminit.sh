#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$SRC" || exit 1
F=osfmk/arm/arm_init.c
echo "=== arm_init.c 中 arm_init() 的流程 ==="
awk '/^arm_init\(|^arm_init_bootstrap/,0' "$F" | grep -nE "vm_init|machine_init|clock_init|serial|PE_init_platform|printf|panic|arm_init_cpu|cpu_start|topology|phys|loader_log|Start\(|__startup" | head -60
echo
echo "=== 关键行号 ==="
grep -n "PE_init_platform\|machine_init\|clock_init\|vm_init\|arm_init_cpu\|topology_init\|ml_parse_cpu_topology\|printf" "$F" | head -40
