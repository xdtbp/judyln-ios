#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp
echo "=== 声明附近 (575-585) ==="
sed -n '575,585p' "$F"
echo "=== gPulse 定义附近 ==="
grep -n "gPulse" "$F"
echo "=== pulseMark 调用 (2270-2276) ==="
sed -n '2270,2276p' "$F"
