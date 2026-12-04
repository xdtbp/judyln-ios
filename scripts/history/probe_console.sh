#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== video console 接口 ==="
grep -rn 'vc_putc\|switch_to_video_console\|switch_to_serial_console' "$X/osfmk/console/"*.c "$X/osfmk/console/"*.h 2>/dev/null | head -20
echo
echo "=== PE_putc / console 输出 ==="
grep -rn 'PE_putc\|pe_putc' "$X/pexpert/" 2>/dev/null | head -10
echo
echo "=== 当前内核源码里有没有触摸 reset 修复（高→低→高）==="
grep -n 'reset\|RESET' "$X/bsd/dev/redwood_sw49410.c" 2>/dev/null | head -12
echo
echo "=== cmdline 里的 debug 与 -v 处理 ==="
grep -rn '"-v"\|DB_LOG\|debug' "$X/pexpert/gen/pe_gen.c" 2>/dev/null | head -8
