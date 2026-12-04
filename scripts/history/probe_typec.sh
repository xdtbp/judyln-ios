#!/bin/bash
echo "=== edk2-sdm845 里 Type-C / USB 相关源 ==="
find /root/edk2-sdm845 -iname '*typec*' -o -iname '*usb*' 2>/dev/null | head -30
echo
echo "=== 搜 TYPE_C / TYPEC 关键字 ==="
grep -rli 'TYPE_C_MODE\|TYPEC_BASE\|type.c.mode' /root/edk2-sdm845 2>/dev/null | head -15
echo
echo "=== PMIC 驱动目录 ==="
find /root/edk2-sdm845 -type d -iname '*Pmic*' 2>/dev/null | head -10
