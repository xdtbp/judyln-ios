#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c
R=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/redwood_adreno.c
echo "=== mi8_gpu_submit 全文 ==="
N=$(grep -n '^mi8_gpu_submit' "$F" | head -1 | cut -d: -f1)
sed -n "${N},$((N+95))p" "$F"
echo
echo "=== redwood_gpu_submit（转发部分） ==="
N2=$(grep -n '^redwood_gpu_submit' "$R" | head -1 | cut -d: -f1)
sed -n "${N2},$((N2+55))p" "$R"
