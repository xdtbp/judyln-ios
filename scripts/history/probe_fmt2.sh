#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1

echo "==================== 1. osmesa_surface_resource 之后 40 行 ===================="
sed -n '320,375p' tools/mesa/freedreno-darwin.patch

echo
echo "==================== 2. redwood_drm_surface 结构体与实现（patch 内） ===================="
grep -rn "redwood_drm_surface\|pixel_format\|struct redwood_drm_surface" tools/mesa/*.patch tools/mesa/*.h 2>/dev/null | head -20

echo
echo "==================== 3. 内核侧 redwood drm 的 surface 属性来源 ===================="
grep -rn "pixel_format\|pixelFormat\|'BGRA'\|0x42475241" xnu-src/xnu-8796.121.2/bsd/dev/*.c xnu-src/xnu-8796.121.2/bsd/dev/*.h 2>/dev/null | head -20
