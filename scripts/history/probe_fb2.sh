#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp
echo "=== MiniIOMobileFramebufferShow 2881-2911 ==="
sed -n '2881,2911p' "$F"
echo
echo "=== RowJob 结构 ==="
grep -n 'struct RowJob' -A 20 "$F" | head -24
echo
echo "=== drawLayer 的目标 buffer ==="
sed -n '1688,1700p' "$F"
echo
echo "=== 找 fPanel / fScreen / dst 指针 ==="
grep -n 'fPanelWidth\|fPanelHeight\|uint32_t \* *f\|fBack\|fPanel' "$F" | head -20
