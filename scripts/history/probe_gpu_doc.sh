#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== GENERIC_PSCI_SMP 定义位置 ==="
grep -rn "GENERIC_PSCI_SMP" "$X" 2>/dev/null | grep -v "\.o:" | head -10
echo
echo "=== mi8_adreno.c 顶部说明（1-60）==="
sed -n '1,60p' "$X/bsd/dev/mi8_adreno.c"
echo
echo "=== mi8_adreno.c 主要步骤标题 ==="
grep -n "^/\* ---- step" "$X/bsd/dev/mi8_adreno.c" | head -40
