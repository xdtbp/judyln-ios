#!/bin/bash
M=/root/dipper-xnu/work/hackios/xnu-deps/build/mesa/mesa-25.0.7
echo "=== freedreno_screen.c 里的 debug 选项 ==="
grep -n "sysmem\|nogmem\|noubwc\|binning\|noblit\|fd_mesa_debug\|DBG_" "$M/src/gallium/drivers/freedreno/freedreno_screen.c" | head -40
echo
echo "=== fd6/fd7 GMEM 使用条件（render target tiling）==="
grep -rn "use_gmem\|can_gmem\|gmem_reason\|FD_MESA_DEBUG\|gmem" "$M/src/gallium/drivers/freedreno/freedreno_gmem.c" 2>/dev/null | head -20
echo
echo "=== 是否已有 darwin patch 改动 tiling/gmem ==="
grep -in "gmem\|sysmem\|tile\|byte\|bgra\|swizzle" /root/dipper-xnu/work/hackios/tools/mesa/freedreno-darwin.patch | head -30
