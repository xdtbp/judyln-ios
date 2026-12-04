#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c
echo "=== mi8_gpu_done 完整实现 (2940-2960) ==="
sed -n '2938,2960p' "$F"
echo
echo "=== g3d_regions 映射方式（找 mmap / map / memory 赋值）==="
grep -n "g3d_regions\[2\]\.memory\|g3d_regions\[2\]\.address\|g3d_regions\[2\]\.size\|\.memory =\|ml_io_map\|io_map\|map_phys\|cacheable\|CACHE\|device" "$F" | head -30
echo
echo "=== 等待/读 fence 时有没有 dc civac / invalidate ==="
grep -n "civac\|invalidate\|InvalidatePoU\|os_atomic\|__builtin_arm_dc\|CleanInvalidate" "$F" | head -20
