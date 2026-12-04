#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1

echo "==================== 1. eagl.c 里所有 IOSurfaceLock（顶 seed 的地方）===================="
grep -n "IOSurfaceLock\|IOSurfaceUnlock" userland/src/eagl.c

echo
echo "==================== 2. 内核里谁读 seed ===================="
grep -rn "seed" xnu-src/xnu-8796.121.2/iokit/Kernel/RedwoodGPU.cpp | head -20
echo "---- MiniIOSurface 侧 ----"
grep -rn "seed" xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOSurface* xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp 2>/dev/null | head -10

echo
echo "==================== 3. redwood_gpu_to_memory 实现 ===================="
grep -rn "redwood_gpu_to_memory" xnu-src/xnu-8796.121.2/bsd/dev/*.c xnu-src/xnu-8796.121.2/bsd/dev/*.h | head -5
sed -n '/^redwood_gpu_to_memory(/,/^}/p' xnu-src/xnu-8796.121.2/bsd/dev/redwood_adreno.c
