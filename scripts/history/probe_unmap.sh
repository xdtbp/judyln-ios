#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c
echo "=== while the core has done 这句的上下文 ==="
grep -n 'while the core has done' "$F"
N=$(grep -n 'while the core has done' "$F" | head -1 | cut -d: -f1)
if [ -n "$N" ]; then
  sed -n "$((N-45)),$((N+25))p" "$F"
fi
echo
echo "=== GPU 频率 / clock ==="
grep -a 'MHz\|freq\|clk\|clock' /g/klog.txt | grep -a 'mi8gpu' | head -12
