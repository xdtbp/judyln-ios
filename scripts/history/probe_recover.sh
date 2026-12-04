#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$X" || exit 1

echo "=== 全树 gpu_recover ==="
grep -rn "gpu_recover" . 2>/dev/null | grep -v "^Binary" | head -20
echo
echo "=== RedwoodGPU.cpp 里对 hang/恢复的处理 ==="
grep -n "recover\|has stopped\|no answer\|report(" iokit/Kernel/RedwoodGPU.cpp | head -20
echo
echo "=== mi8_adreno.c 提供的对外符号（redwood_input.h 里声明的） ==="
grep -n "mi8_gpu_" bsd/dev/mi8_adreno.c | grep -v "static" | head -20
echo
echo "=== redwood_adreno.c 里 hang 后的处理 ==="
grep -n "recover\|reset and start\|has stopped answering" bsd/dev/redwood_adreno.c | head -20
