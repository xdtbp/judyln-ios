#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp
echo "=== 行数 ==="; wc -l $F
echo "=== begin/render/finish 定义与打印 ==="
grep -n "begin_update\|render_update\|finish_update\|no accelerated renderer\|fSwapsShown" $F | head -40
