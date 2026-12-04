#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp
echo "=== presenter() 1946-1982 ==="
sed -n '1946,1982p' "$F"
echo
echo "=== show() 结尾 2150-2260（找 return）==="
sed -n '2150,2260p' "$F"
