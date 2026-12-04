#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev
echo "===== redwood_cpufreq.c ddr_quiesce 函数（640-704）====="
sed -n '640,704p' redwood_cpufreq.c
echo ""
echo "===== redwood_audio.c 350-354（调用 camera/speaker 处）====="
sed -n '345,354p' redwood_audio.c
