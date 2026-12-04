#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c
echo "=== smmu / map 相关函数 ==="
grep -n 'smmu\|SMMU\|_map\|unmap\|iommu' "$F" | head -40
echo
echo "=== KEEP_RING / fence / submit 关键常量 ==="
grep -n 'KEEP_RING_WORDS\|KEEP_RING_SIZE\|KEEP_FENCE\|KEEP_MAX\|KEEP_IB\|MI8_KEEP' "$F" | head -20
