#!/bin/bash
B=/root/dipper-xnu/work/hackios/userland/build.sh
echo "=== metal 块的门控 if（185-200 行）==="
sed -n '185,200p' "$B"
echo
echo "=== 内核侧 metal=1 处理 ==="
grep -nE "metal=1|MetalPluginName|MetalPluginClassName|metal" /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp 2>/dev/null | head -20
echo
echo "=== 内核二进制里是否含 MetalPluginName（当前 faultib 内核）==="
python3 -c "
d=open('/mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/kernel-gpu-faultib.macho','rb').read()
for s in [b'MetalPluginName', b'MetalPluginClassName', b'RedwoodMetal']:
    print(' ', s.decode(), d.count(s))
"
