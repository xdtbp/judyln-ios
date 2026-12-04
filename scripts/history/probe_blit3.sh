#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
S=userland/src/redwoodmetal.m
echo "=== Buffer: contents 指针 / length ==="
grep -nE 'contents|_data|_length|length|replaceRegion|getBytes|struct rwa_buffer|mesa\.' "$S" | sed -n '1,50p'
echo
echo "=== Texture: getBytes / replaceRegion ==="
grep -nE 'replaceRegion|getBytes|_texture|mesa\.texture|_shape|rowBytes|bytesPerRow' "$S" | sed -n '1,50p'
