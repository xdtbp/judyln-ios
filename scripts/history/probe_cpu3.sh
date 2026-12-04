#!/bin/bash
L=/root/dipper-xnu/work/hackios/xnuloader/loader.c
echo "=== platform 条目 726-775 ==="
sed -n '726,775p' "$L"
echo
echo "=== build.sh ==="
cat /root/dipper-xnu/work/hackios/xnuloader/build.sh
