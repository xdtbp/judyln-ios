#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
S=userland/src/redwoodmetal.m
echo "=== Buffer 的 @interface（1080-1160） ==="
sed -n '1080,1160p' "$S"
echo
echo "=== CommandBuffer @interface（3655-3675） ==="
sed -n '3655,3675p' "$S"
echo
echo "=== RenderEncoder @interface（4195-4212） ==="
sed -n '4195,4212p' "$S"
echo
echo "=== texture_write / texture_read 的既有调用示例 ==="
grep -n 'mesa.texture_write\|mesa.texture_read\|texture_write(\|texture_read(' "$S" | head -10
