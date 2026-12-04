#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
S=userland/src/redwoodmetal.m
echo "=== 行数 ==="; wc -l "$S"
echo "=== Blit 现状 ==="; grep -in 'blit' "$S" | head -20
echo "=== encoder 相关 ==="; grep -inE 'newCommandBuffer|newRenderCommandEncoder|newComputeCommandEncoder|newBlitCommandEncoder|endEncoding|BlitCommandEncoder|RenderCommandEncoder|ComputeCommandEncoder' "$S" | head -40
echo "=== @implementation 类 ==="; grep -n '@implementation' "$S" | head -40
