#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== switch_to_video_console 的调用点 ==="
grep -rn 'switch_to_video_console' "$X" --include=*.c --include=*.cpp --include=*.h 2>/dev/null | grep -v 'serial_protos.h\|serial_general.c' | head -10
echo
echo "=== pe_init.c 里 console 选择逻辑 ==="
grep -n 'cons_ops_index\|CONS_OPS\|video_console\|CommandLine\|parse_boot_argn' "$X/pexpert/arm/pe_init.c" | head -20
echo
echo "=== loader 设置的 Video.v_display ==="
grep -n 'v_display\|v_baseAddr\|Video\.' /root/dipper-xnu/work/hackios/xnuloader/loader.c | head -12
