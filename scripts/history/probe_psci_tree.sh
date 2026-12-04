#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd $X || exit 1

echo "=== psci_smp.c 是否存在、是否进 build ==="
ls -la osfmk/arm64/psci_smp.c 2>&1
grep -rn "psci_smp" osfmk/conf/files* 2>/dev/null | head
echo
echo "=== 文件头 40 行 ==="
sed -n '1,40p' osfmk/arm64/psci_smp.c 2>/dev/null
echo
echo "=== PE_cpu_start 定义 ==="
grep -rn "PE_cpu_start" osfmk iokit pexpert libkern 2>/dev/null | head -20
