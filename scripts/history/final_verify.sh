#!/bin/bash
R=/root/sda-boot/rootx
echo "=== A) ramdisk 内 metal 全家桶 ==="
7z l /root/sda-boot/root-metal.apfs 2>/dev/null | grep -iE "libredwoodair|libredwoodmetal|RedwoodMetal|air_run|metal_props|com.redwood.metal" 
echo
echo "=== B) 文件哈希/大小（rootx 侧）==="
ls -la "$R/lib/libredwoodair.dylib" "$R/lib/libredwoodmetal.dylib" "$R/lib/RedwoodMetal.bundle/RedwoodMetal" "$R/bin/air_run" "$R/bin/metal_props" 2>/dev/null | awk '{print $5, $9}'
sha256sum "$R/lib/libredwoodair.dylib" "$R/lib/libredwoodmetal.dylib" "$R/bin/metal_props" 2>/dev/null | cut -c1-16,66-
echo
echo "=== C) 系统镜像里的 bundle 链接 ==="
7z l /root/hackios/userland/system.apfs 2>/dev/null | grep -F "System/Library/Extensions/RedwoodMetal.bundle"
echo
echo "=== D) 内核钩子 ==="
python3 -c "
d=open('/mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/kernel-gpu-faultib.macho','rb').read()
print('MetalPluginName', d.count(b'MetalPluginName'), '| MetalPluginClassName', d.count(b'MetalPluginClassName'))
"
echo
echo "=== E) 上一次真机日志里的 IOAcceleratorES（服务是否真的存在）==="
grep -ac "IOAcceleratorES" /g/klog.txt 2>/dev/null || echo 0
grep -a "IOAcceleratorES" /g/klog.txt 2>/dev/null | head -3 | cut -c1-150
echo
echo "=== F) U 盘 loader 版本 ==="
ls -la /g/loader.efi /g/payload.bin /g/judyln-run.efi 2>/dev/null | awk '{print $5, $9}'
