#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
echo "=== loader.c: 所有含 CPU_ON 的字符串 ==="
grep -n '"psci:' xnuloader/loader.c | head -20
echo
echo "=== loader.c 2440-2540 ==="
sed -n '2440,2540p' xnuloader/loader.c
