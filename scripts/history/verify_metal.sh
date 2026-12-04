#!/bin/bash
echo "=== 1) ramdisk 内容核对（7z） ==="
7z l /root/sda-boot/root-metal.apfs 2>/dev/null | grep -iE "libredwoodair|libredwoodmetal|RedwoodMetal|air_run|Name =|libredwood-gl" | head -20
echo
echo "=== 2) 找系统镜像（system.apfs）候选 ==="
ls -la /root/sda-boot/*.apfs 2>/dev/null | awk '{print $5, $9}'
echo
echo "=== 3) 系统镜像里是否有 RedwoodMetal.bundle 链接 ==="
for f in /root/sda-boot/system*.apfs /root/sda-boot/ios*.apfs; do
  [ -f "$f" ] || continue
  echo "--- $f ---"
  7z l "$f" 2>/dev/null | grep -iE "System/Library/Extensions" | head -5
done
echo
echo "=== 4) 内核 metal=1 钩子（再确认） ==="
python3 -c "
d=open('/mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/kernel-gpu-faultib.macho','rb').read()
for s in [b'MetalPluginName', b'MetalPluginClassName', b'metal=%u: this service takes']:
    print(' ', s.decode(), d.count(s))
"
