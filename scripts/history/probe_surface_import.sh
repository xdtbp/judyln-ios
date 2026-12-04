#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
echo "=== 内核侧：IOSurface → GPU buffer 的路径 ==="
grep -rln "kHakiosSurface\|kMsmGem\|import.*surface\|surface.*import\|EGLImage\|egl_image" xnu-src/xnu-8796.121.2/bsd/dev/ xnu-src/xnu-8796.121.2/iokit/Kernel/ 2>/dev/null | head
echo
echo "=== redwood-drm shim 里 surface 相关 ==="
grep -rn "surface\|IOSurface\|0x4\|kHakiosSurface" tools/mesa/redwood-drm/redwood_drm.c 2>/dev/null | head -20
echo
echo "=== freedreno-darwin.patch 里 surface/import ==="
grep -rn "surface\|import\|EGLImage\|egl" tools/mesa/freedreno-darwin.patch 2>/dev/null | head -20
