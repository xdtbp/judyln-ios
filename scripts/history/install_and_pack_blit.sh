#!/bin/bash
set -e
U=/root/dipper-xnu/work/hackios/userland
R=/root/sda-boot/rootx

echo "=== 1) 装入 blit 版 bundle + dylib 到 rootx ==="
cp "$U/obj/RedwoodMetal" "$R/lib/RedwoodMetal.bundle/RedwoodMetal"
cp "$U/obj/libredwoodmetal.dylib" "$R/lib/libredwoodmetal.dylib"
printf 'origin+gate+blit\nbuilt %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$R/etc/metal_build"
ls -la "$R/lib/RedwoodMetal.bundle/RedwoodMetal" "$R/lib/libredwoodmetal.dylib"
cat "$R/etc/metal_build"

echo "=== 2) 打包 ramdisk ==="
cd /root/dipper-xnu/work/hackios
python3 tools/apfs/mkapfs.py -z --plain fw -o /root/sda-boot/root-metal.apfs "redwood=$R" 2>&1 | tail -4
ls -la /root/sda-boot/root-metal.apfs
sha256sum /root/sda-boot/root-metal.apfs

echo "=== 3) 拷贝到 C 盘供回读校验/打包 ==="
cp /root/sda-boot/root-metal.apfs /mnt/c/tmp_apfs/ramdisk-blit.apfs
echo done
