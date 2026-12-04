#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
E=userland/src/eagl.c

echo "==================== 1. scan_ready / scan_call / scan_texture ===================="
sed -n '/^scan_ready(/,/^}/p' $E
echo "---- scan_call ----"
sed -n '/^scan_call(/,/^}/p' $E | head -40

echo
echo "==================== 2. 谁提供 scan_texture（显示驱动侧）===================="
grep -rn "scan" xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp | grep -i "iodamage\|scaled\|scan_texture\|miniioscan" | head -10
grep -rn "kRedwoodScan\|MiniIOScan" xnu-src/xnu-8796.121.2/iokit/Kernel/*.cpp | head -6

echo
echo "==================== 3. 参考文档里 glblit / glscan 的说法 ===================="
grep -rn "glblit\|glscan" /mnt/d/DL/refs/hackios-web-main/hackios-web-main/content/docs/*.md /mnt/d/DL/refs/hackios-web-main/hackios-web-main/content/docs/**/*.md 2>/dev/null | head -10
