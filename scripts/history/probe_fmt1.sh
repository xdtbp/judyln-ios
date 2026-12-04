#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1

echo "==================== 1. Mesa patch: osmesa_surface_resource 全文 ===================="
grep -n "osmesa_surface_resource" tools/mesa/freedreno-darwin.patch | head

echo
echo "==================== 2. 该函数所在 hunk（格式化相关） ===================="
awk '/osmesa_surface_resource/{found=1} found' tools/mesa/freedreno-darwin.patch | head -130

echo
echo "==================== 3. 整个 patch 里出现 BGRA / pixel_format 的位置 ===================="
grep -n "BGRA\|0x42475241\|pixel_format\|PIPE_FORMAT_B8G8R8A8\|PIPE_FORMAT_A8B8G8R8\|PIPE_FORMAT_R8G8B8A8\|PIPE_FORMAT_B8G8R8X8" tools/mesa/freedreno-darwin.patch | head -60
