#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp
echo "=== show() 实现（2110-2280）==="
sed -n '2110,2280p' "$F"
echo
echo "=== present/flush/DSI/panel 相关函数 ==="
grep -n "present\|DSI\|dsi\|panel\|flush\|DCS\|mipi\|MIPI\|swap\|fBase\|framebuffer" "$F" | head -40
