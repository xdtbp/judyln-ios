#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== GENERIC_PSCI_SMP 定义处 ==="
grep -rn "GENERIC_PSCI_SMP" $X 2>/dev/null | head -20
echo
echo "=== psci_smp.c 在编译清单里吗 ==="
grep -rn "psci_smp" $X/bsd/conf/files $X/bsd/conf/files.arm64 $X/osfmk/conf/files 2>/dev/null | head
echo
echo "=== IOPMGR 类 / gPMGR 实现（port 是否提供）==="
grep -rln "class IOPMGR\|IOPMGR::\|enableCPUCore" $X/iokit $X/osfmk 2>/dev/null | head -10
echo
echo "=== AppleARMSMP.cpp 是否在 arm64 编译清单 ==="
grep -rn "AppleARMSMP" $X/iokit/conf/files* $X/iokit/conf/*.arm64 $X/config 2>/dev/null | head
echo
echo "=== PE_cpu_start 符号最终来自哪（all-kpi.exp / symbols）==="
grep -rn "AppleARMSMP\|IOCPU" $X/osfmk/conf/files.arm64 $X/iokit/conf/files.arm64 $X/iokit/Kernel/conf* 2>/dev/null | head
