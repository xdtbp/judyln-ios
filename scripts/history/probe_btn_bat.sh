#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev
echo "===== redwood_buttons.c: 地址 + PMIC 线索 ====="
grep -nE "0x[0-9a-f]{8}|PMI8998|PM8998|PMI7325|PM8350|PM7250|SPMI|0xc000|0xc00|slave" redwood_buttons.c | head -30
echo ""
echo "===== redwood_battery.c 全文（198行）====="
cat -n redwood_battery.c
