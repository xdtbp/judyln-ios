#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
F="$X/bsd/dev/mi8_adreno.c"
cd "$X" || exit 1

echo "=== gpu_init 2286-2365 ==="
sed -n '2286,2365p' "$F"
echo
echo "=== gpu_cp_start 2375-2435 ==="
sed -n '2375,2435p' "$F"
