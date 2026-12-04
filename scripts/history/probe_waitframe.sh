#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1

echo "==================== 1. 显示驱动是否自己等 GPU（RedwoodWaitsForGPU）===================="
grep -rn "RedwoodWaitsForGPU" --include=*.cpp --include=*.c --include=*.h xnu-src/xnu-8796.121.2/ 2>/dev/null | head -10

echo
echo "==================== 2. MiniIOSurfaceDrawn 的等待实现 ===================="
grep -rn "MiniIOSurfaceDrawn\|displayReaders\|drawn" --include=*.cpp xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp 2>/dev/null | head -20

echo
echo "==================== 3. eagl.c 里 glwait / glsync / glcopy / glblit 解析 ===================="
grep -n "glwait\|glsync\|glcopy\|glblit\|glfetch\|gpu_push_ms" userland/src/eagl.c | head -20

echo
echo "==================== 4. boot-args 文档里 glwait 的说明 ===================="
grep -rn "glwait" /mnt/d/DL/refs/hackios-web-main/hackios-web-main/content/docs/*.md 2>/dev/null | head -10
