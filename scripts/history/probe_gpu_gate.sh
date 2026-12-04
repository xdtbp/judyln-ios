#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev
echo "===== mi8_adreno.c 的 boot-arg 门控 ====="
grep -nE "PE_parse_boot_argn\(\"(gpu|mi8gpu|adreno|mi8)\"" mi8_adreno.c | head -20
echo ""
echo "===== redwood_adreno.c 的 boot-arg 门控 ====="
grep -nE "PE_parse_boot_argn\(\"(gpu|adreno|redwood)\"" redwood_adreno.c | head -20
echo ""
echo "===== mi8_adreno_init 定义位置与开头 ====="
grep -n "mi8_adreno_init\|mi8_gpu_kept" mi8_adreno.c | head -10
echo ""
echo "===== redwood_adreno 的 start_by_itself 判定 ====="
grep -n "start_by_itself\|redwood_gpu_ready\|is this the\|chip_id\|0x60[0-9]\|0x618\|adreno 642\|642L" redwood_adreno.c | head -15
