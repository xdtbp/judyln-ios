#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev
echo "===== redwood_cpufreq.c 头部 1-70 行 ====="
sed -n '1,70p' redwood_cpufreq.c
