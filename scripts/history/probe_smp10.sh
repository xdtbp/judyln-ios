#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== GenericARMPE.cpp 行数 ==="
wc -l $X/iokit/Kernel/GenericARMPE.cpp
echo
echo "=== GenericARMPE.cpp 里 cpu/processor/register/start/boot 相关 ==="
grep -n "ml_processor_register\|cpu_bootstrap\|psci\|processor_start\|PE_cpu_start\|cpu_start\|start_cpu\|GenericARMCPU\|initCPU\|boot" $X/iokit/Kernel/GenericARMPE.cpp | head -40
