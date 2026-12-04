#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
F="$X/osfmk/arm64/psci_smp.c"
echo "=== psci_smp_init 100-175 ==="
sed -n '100,175p' "$F"
echo
echo "=== psci_call ==="
awk '/^psci_call\(/,/^}/' "$F" | head -60
echo
echo "=== start.s 二级核入口 340-420 ==="
sed -n '340,420p' "$X/osfmk/arm64/start.s"
