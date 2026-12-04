#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev
echo "===== redwood_cpufreq.c: boot-arg 门控 + init 函数 + 地址 ====="
grep -nE "PE_parse_boot_argn|cpufreq=|redwood_cpufreq_init|redwood_ddr_quiesce|0x18591000|0x80860000|0x18220000|0x17d43000|0x85e00000|0x179c0000|static void|static int" redwood_cpufreq.c | head -50
