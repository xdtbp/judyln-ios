#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$SRC" || exit 1
echo "=== pe_init.c: PE_setup_platform 调用点 ==="
grep -n "PE_setup_platform\|pe_arm_init_interrupts\|pe_arm_init_debug" pexpert/arm/pe_init.c | head
echo
echo "=== arm_init.c: arm_init_cpu 开头 ==="
sed -n '684,730p' osfmk/arm/arm_init.c
echo
echo "=== arm_init.c: arm_init 的变量声明区（插入点） ==="
sed -n '344,366p' osfmk/arm/arm_init.c
