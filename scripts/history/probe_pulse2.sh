#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp
echo "=== pulseMark 实现 ==="
grep -n "pulseMark\|gPulse\|fb_pulse" "$F"
echo "=== 函数体 ==="
sed -n "$(grep -n 'IOMobileFramebuffer::pulseMark' "$F" | head -1 | cut -d: -f1),+60p" "$F"
echo "=== 调用点 ==="
grep -n "pulseMark ()" "$F"
