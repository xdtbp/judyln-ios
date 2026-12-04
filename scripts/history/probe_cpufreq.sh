#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2 || exit 1

echo "==================== 1. SDM845 的频率/电压相关（APCS/OSM/CPR/EPSS）===================="
grep -rniE "0x17d43000|apcs|osm_|osm\b|qcom.*cpr|\bcpr\b|epss" --include=*.c --include=*.cpp --include=*.h bsd/dev iokit/Kernel pexpert 2>/dev/null | grep -viE "BUILD/" | head -15

echo
echo "==================== 2. judyln 专属文件里有没 CPU 频率 ===================="
ls bsd/dev/ | grep -iE "judyln|cpu|clk|clock" | head -10

echo
echo "==================== 3. 内核启动时有没有打印 CPU 频率/时钟 ===================="
grep -rniE "MHz|kHz|freq" --include=*.c bsd/dev/mi8_*.c 2>/dev/null | head -8

echo
echo "==================== 4. cpufreq 驱动在哪些文件里被调用 ===================="
grep -rn "redwood_cpufreq\|cpufreq_start\|cpufreq" --include=*.c --include=*.cpp bsd/dev/*.c iokit/Kernel/*.cpp 2>/dev/null | grep -v "redwood_cpufreq.c:" | head -10
