#!/bin/bash
set -e
U=/root/dipper-xnu/work/hackios/userland
R=/root/sda-boot/rootx

echo "=== 装入 libredwood-gl.dylib（含拒绝原因诊断）+ 之前已装的 blit bundle ==="
cp "$U/obj/libredwood-gl.dylib" "$R/lib/"
printf 'origin+gate+blit+refuse-log\nbuilt %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$R/etc/metal_build"
ls -la "$R/lib/libredwood-gl.dylib" "$R/lib/RedwoodMetal.bundle/RedwoodMetal"
cat "$R/etc/metal_build"

echo "=== 打包 ramdisk ==="
cd /root/dipper-xnu/work/hackios
python3 tools/apfs/mkapfs.py -z --plain fw -o /root/sda-boot/root-metal.apfs "redwood=$R" 2>&1 | tail -3
ls -la /root/sda-boot/root-metal.apfs
sha256sum /root/sda-boot/root-metal.apfs
cp /root/sda-boot/root-metal.apfs /mnt/c/tmp_apfs/ramdisk-refuse.apfs
echo done
