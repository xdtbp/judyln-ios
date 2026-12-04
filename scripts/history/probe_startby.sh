#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev
echo "===== redwood_adreno.c start_by_itself() 实现（4034-4070）====="
sed -n '4034,4070p' redwood_adreno.c
