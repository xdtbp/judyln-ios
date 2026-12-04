#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
S=userland/src/redwoodmetal.m
echo "=== CommandBuffer 创建 encoder（3770-3815） ==="
sed -n '3770,3815p' "$S"
echo
echo "=== RedwoodMetalTexture 头（2788-2860） ==="
sed -n '2788,2860p' "$S"
