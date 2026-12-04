#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$SRC" || exit 1
echo "=== GenericARMPE.cpp: start() 的流程 ==="
grep -n "start(\|PE_arm_\|clock\|gic\|GIC\|ml_parse_cpu_topology\|topology\|cpu_register\|printf" iokit/Kernel/GenericARMPE.cpp | sed -n '1,60p'
echo
echo "=== start() 函数体 ==="
awk '/^start\(IOService \* provider\)/,/^}/' iokit/Kernel/GenericARMPE.cpp | head -80
