#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c
echo "=== 'the core has done' / keep_fence / mi8_gpu_done ==="
grep -n "the core has done\|keep_fence\|mi8_gpu_done\|fence status\|KEEP_FENCE\|g3d_regions\[2\]\|+ 0x40\|FENCE_AT" "$F" | head -30
echo
echo "=== mi8_gpu_done 实现 ==="
sed -n "$(grep -n 'mi8_gpu_done' "$F" | head -1 | cut -d: -f1),+25p" "$F"
