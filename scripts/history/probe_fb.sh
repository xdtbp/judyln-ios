#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp
echo "=== 文件行数 ==="; wc -l "$F"
echo
echo "=== flip / swap / 送屏幕 相关 ==="
grep -n 'flip\|swap\|Flip\|Swap\|present\|Present\|blit\|Blt\|memcpy\|IOSurface' "$F" | head -40
echo
echo "=== selector 表 ==="
grep -n 'case kMini\|::.*(' "$F" | head -30
