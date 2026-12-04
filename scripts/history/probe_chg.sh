#!/bin/bash
D=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev
K=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2

echo "=== bsd/dev 里充电相关文件 ==="
ls "$D" | grep -iE 'charg|smb2|batt|power|usb|fuel'

echo
echo "=== 搜 IINLIM / APSD / HVDCP / FCC 关键字 ==="
grep -rln 'IINLIM\|APSD\|HVDCP\|FAST_CHARGER\|0x1330\|0x1061' "$D" 2>/dev/null | head

echo
echo "=== redwood_buttons.c 中充电相关行 ==="
grep -n 'usbin\|chg\|APSD\|current\|CURRENT\|0x130\|0x1006\|0x1010' "$D/redwood_buttons.c" 2>/dev/null | head -40

echo
echo "=== redwood_buttons.c 行数 ==="
wc -l "$D/redwood_buttons.c" 2>/dev/null

echo
echo "=== 有没有写 SPMI 的函数（spmi_write）==="
grep -rn 'spmi_write\|spmi_reg_write' "$D"/*.c 2>/dev/null | head -10
