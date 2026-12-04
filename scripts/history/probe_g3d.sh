#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== g3d_regions 结构定义 ==="
grep -n "struct.*region\|g3d_regions\[\|\.memory\|\.address\|\.size" $X/bsd/dev/mi8_adreno.c | grep -iE 'region|g3d' | head -30
echo
echo "=== g3d_regions 赋值（找 map 函数）==="
grep -n "g3d_regions\[.*\]\.\(memory\|address\|size\) *=" $X/bsd/dev/mi8_adreno.c | head -20
echo
echo "=== 定义 g3d_regions 的行及其类型 ==="
grep -n "g3d_regions" $X/bsd/dev/mi8_adreno.c | head -5
echo
echo "=== to_memory 实现 ==="
grep -n -A15 "^to_memory\|to_memory(" $X/bsd/dev/mi8_adreno.c | head -40
