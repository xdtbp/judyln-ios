#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2 || exit 1

echo "==================== 1. RedwoodGPU.cpp 里 gpuWait ===================="
sed -n '/^gpuWait(/,/^}/p' iokit/Kernel/RedwoodGPU.cpp

echo
echo "==================== 2. GPU_ASK_AGAIN_US / GPU_PATIENCE_MS / gpu_push_ms 定义 ===================="
grep -rn "GPU_ASK_AGAIN_US\|GPU_PATIENCE_MS\|gpu_push_ms\|gGPUPushMS\|GPU_PUSH" iokit/Kernel/RedwoodGPU.cpp bsd/dev/redwood_adreno.c bsd/dev/redwood_adreno.h 2>/dev/null | head -30

echo
echo "==================== 3. redwood_gpu_wait 实现 ===================="
grep -n "redwood_gpu_wait\|redwood_gpu_last\|redwood_gpu_submit" bsd/dev/redwood_adreno.c | head -20
sed -n '/^redwood_gpu_wait(/,/^}/p' bsd/dev/redwood_adreno.c
