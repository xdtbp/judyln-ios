#!/bin/bash
REF=/mnt/d/DL/refs/hackios-xnu-kernel-main\ \(1\)/hackios-xnu-kernel-main
OUR=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
R="$REF/xnu/files/iokit/Kernel/MiniIOMobileFramebuffer.cpp"
O="$OUR/iokit/Kernel/MiniIOMobileFramebuffer.cpp"

echo "==================== 1. 两边行数与哈希 ===================="
wc -l "$R" "$O" 2>/dev/null
md5sum "$R" "$O" 2>/dev/null

echo
echo "==================== 2. 参考项目里的 fb_flip / fb_queue / 缓冲数 ===================="
grep -n "fb_flip\|fbqueue\|fb_queue\|gFlip\|fFlipOn\|vblank\|60 Hz\|vsync" "$R" 2>/dev/null | head -20

echo
echo "==================== 3. 我们这边同样的关键字 ===================="
grep -n "fb_flip\|fb_queue\|gFlip\|fFlipOn\|vsync" "$O" 2>/dev/null | head -20

echo
echo "==================== 4. 参考项目是否有 DPU 直接扫描输出（scanout） ===================="
grep -n "scanout\|dpu\|DPU\|latched\|pending" "$R" 2>/dev/null | head -15
