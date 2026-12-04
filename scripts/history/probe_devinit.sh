#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
echo "=== RedwoodGPU client opened 位置 ==="
grep -n "RedwoodGPU client opened" userland/src/redwoodmetal.m
echo "=== 上下文 ==="
N=$(grep -n "RedwoodGPU client opened" userland/src/redwoodmetal.m | head -1 | cut -d: -f1)
sed -n "$((N-30)),$((N+6))p" userland/src/redwoodmetal.m
echo "=== 所有 init 方法 ==="
grep -n "^- (instancetype)init" userland/src/redwoodmetal.m | head -20
