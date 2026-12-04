#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd $X || exit 1

echo "=== 全树 psci_smp 引用 ==="
grep -rn "psci_smp" osfmk iokit pexpert bsd libkern 2>/dev/null | head -20
echo
echo "=== GenericARMPE.cpp 里 start/CPU 相关 ==="
grep -n "start\|psci\|cpu" iokit/Kernel/GenericARMPE.cpp | head -40
echo
echo "=== cpu.c 900-980 ==="
sed -n '900,980p' osfmk/arm64/cpu.c
