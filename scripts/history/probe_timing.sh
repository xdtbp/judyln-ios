#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
E=userland/src/eagl.c

echo "==================== 1. summary 打印处（含各项统计） ===================="
N=$(grep -n "waiting for the picture to be drawn" $E | head -1 | cut -d: -f1)
echo "line=$N"
sed -n "$((N-30)),$((N+20))p" $E

echo
echo "==================== 2. wait_us 在哪里累加 ===================="
grep -n "wait_us\|flush_us\|readback_us\|tex_us\|drm_us" $E | head -30

echo
echo "==================== 3. frame_end / glFinish ===================="
grep -n "glFinish\|glFlush\|frame_end\|frame_begin" $E | head -30
