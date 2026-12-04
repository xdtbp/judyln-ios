#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev
echo "===== redwood_adreno.c stop 函数（3280-3340）====="
sed -n '3280,3340p' redwood_adreno.c
echo ""
echo "===== redwood_adreno.c init 函数（4070-4120）====="
sed -n '4070,4120p' redwood_adreno.c
