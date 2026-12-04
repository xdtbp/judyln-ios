#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== -v / DB_LOG 解析 ==="
grep -rn 'DB_LOG\|DB_KPRT\|"-v"' "$X/osfmk/kern/debug.c" "$X/pexpert/gen/pe_gen.c" 2>/dev/null | head -15
echo
echo "=== video console 启用条件 ==="
grep -rn 'video.enabled\|vc_enable\|PE_state.video' "$X/pexpert/"*.c "$X/pexpert/"*/*.c 2>/dev/null | head -15
echo
echo "=== vc_putc 实现位置 ==="
grep -n 'vc_putc' "$X/osfmk/console/video_console.c" | head -5
echo
echo "=== serial_general 的 switch 实现 ==="
sed -n '95,130p' "$X/osfmk/console/serial_general.c"
