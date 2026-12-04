#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$X" || exit 1

echo "=== hw_init include 里搜 SW_RESET / INT_CLEAR ==="
grep -n "SW_RESET\|INT_CLEAR\|INT_0_STATUS\|0x0182\|0x182\|0x0202" bsd/dev/mi8_a630_hw_init.inc | head -15
echo
echo "=== mi8_adreno.c 里所有 0x02xx / 0x01xx 的 word 用法 ==="
grep -n "0x0201\|0x0202\|0x0210\|0x0182\|0x0808\|0x0806\|0x0807" bsd/dev/mi8_adreno.c | head -20
echo
echo "=== redwood_adreno.c 里 RBBM_SW_RESET_CMD 的定义 ==="
grep -n "RBBM_SW_RESET_CMD\|RBBM_INT_CLEAR_CMD" bsd/dev/redwood_adreno.c | head -10
