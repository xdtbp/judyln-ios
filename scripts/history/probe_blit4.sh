#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
S=userland/src/redwoodmetal.m
echo "=== 函数指针签名 505-545 ==="
sed -n '505,545p' "$S"
echo
echo "=== RedwoodMetalBuffer 类（2580-2660） ==="
sed -n '2580,2660p' "$S"
