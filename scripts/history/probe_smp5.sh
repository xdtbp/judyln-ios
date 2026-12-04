#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== IOCPU.cpp PE_cpu_start ==="
sed -n '70,120p' $X/iokit/Kernel/IOCPU.cpp
echo
echo "=== AppleARMSMP.cpp PE_cpu_start ==="
sed -n '250,300p' $X/iokit/Kernel/arm/AppleARMSMP.cpp
echo
echo "=== 哪个文件参与编译 ==="
grep -rn "AppleARMSMP\|IOCPU.cpp" $X/osfmk/conf/* $X/iokit/conf/* $X/config/* 2>/dev/null | head -10
