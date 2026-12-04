#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
L=/root/dipper-xnu/work/hackios/xnuloader/loader.c
echo "=== 谁打印 'answers 0 to the request' ==="
grep -n "answers" $X/osfmk/arm64/psci_smp.c $L 2>/dev/null
echo
echo "=== psci_smp.c 155-235 ==="
sed -n '155,235p' $X/osfmk/arm64/psci_smp.c
echo
echo "=== psci_smp_init 116-140 ==="
sed -n '110,140p' $X/osfmk/arm64/psci_smp.c
