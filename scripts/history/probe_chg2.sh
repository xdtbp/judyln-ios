#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/redwood_buttons.c
echo "=== 1-120 行（peripheral 结构 / SPMI 地址计算）==="
sed -n '1,120p' "$F"
echo
echo "=== SPMI 读写函数实现 ==="
grep -n 'spmi_read\|spmi_command\|SPMI_\|REG_RT_STATUS' "$F" | head -30
