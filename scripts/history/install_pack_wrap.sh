#!/bin/bash
# Install the new Mesa and the new OpenGL ES library into the ramdisk tree, then pack it.
set -e
U=/root/dipper-xnu/work/hackios/userland
M=/root/dipper-xnu/work/hackios/xnu-deps/build/mesa/out
R=/root/sda-boot/rootx

echo "=== 装入新的 libOSMesa / libredwood-gl / libredwoodair ==="
cp "$M/libOSMesa.8.dylib" "$R/lib/"
cp "$U/obj/libredwood-gl.dylib" "$R/lib/"
[ -f "$M/libredwoodair.dylib" ] && cp "$M/libredwoodair.dylib" "$R/lib/"
printf 'origin+gate+blit+refuse-log+wrap\nbuilt %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$R/etc/metal_build"
ls -la "$R/lib/libOSMesa.8.dylib" "$R/lib/libredwood-gl.dylib" "$R/lib/libredwoodair.dylib"
cat "$R/etc/metal_build"

echo "=== 打包 ramdisk ==="
cd /root/dipper-xnu/work/hackios
python3 tools/apfs/mkapfs.py -z --plain fw -o /root/sda-boot/root-metal.apfs "redwood=$R" 2>&1 | tail -3
ls -la /root/sda-boot/root-metal.apfs
sha256sum /root/sda-boot/root-metal.apfs
cp /root/sda-boot/root-metal.apfs /mnt/c/tmp_apfs/ramdisk-wrap.apfs
echo done
