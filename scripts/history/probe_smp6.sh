#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
F=$X/iokit/Kernel/arm/AppleARMSMP.cpp
echo "=== 文件行数 ==="; wc -l $F
echo "=== psci 相关 ==="; grep -n "psci" $F | head
echo "=== cpu_boot_thread ==="; sed -n "$(grep -n 'cpu_boot_thread' $F | head -1 | cut -d: -f1),+70p" $F
echo
echo "=== PE_cpu_start 全文（从定义行往后 45 行）==="
sed -n "$(grep -n '^PE_cpu_start' $F | head -1 | cut -d: -f1),+45p" $F
