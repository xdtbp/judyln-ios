#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp
echo "=== swapEnd / swapBegin 定义 ==="
grep -n 'swapBegin\|swapEnd\|SwapBegin\|SwapEnd\|gSwapCount\|frameCount' "$F" | head -20
echo
echo "=== 找 swap 主函数 ==="
grep -n '^IOMobileFramebuffer::\|^MiniIO' "$F" | head -30
echo
echo "=== framebuffer 物理地址 / 映射 ==="
grep -n '0x9d400000\|gBoot\|fb_base\|FramebufferAddress\|gScreen' "$F" | head -20
