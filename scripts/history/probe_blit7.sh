#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
S=userland/src/redwoodmetal.m
echo "=== _MTLCommandEncoder 定义（800-830） ==="
sed -n '800,830p' "$S"
echo
echo "=== RedwoodMetalRenderEncoder / ComputeEncoder 的 @interface ==="
grep -nE '@interface RedwoodMetalRenderEncoder|@interface RedwoodMetalComputeEncoder|@interface RedwoodMetalCommandBuffer|@interface RedwoodMetalWork|@interface RedwoodMetalCommandQueue' "$S"
echo
echo "=== RenderEncoder initWith... （4212-4260） ==="
sed -n '4212,4260p' "$S"
