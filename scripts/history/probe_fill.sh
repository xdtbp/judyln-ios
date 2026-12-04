#!/bin/bash
L=/root/dipper-xnu/work/hackios/xnuloader/loader.c
echo "=== loader 里的清屏/填色 ==="
grep -n "0x00[0-9a-fA-F]\{6\}\|memset\|fill\|clear the screen\|background" $L | grep -i "screen\|fill\|clear\|memset\|base" | head -20
echo
echo "=== SCREEN 结构 ==="
grep -n "SCREEN" $L | head -12
