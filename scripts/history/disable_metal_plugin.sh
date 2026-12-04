#!/bin/bash
# Take the Metal plugin out of discovery's reach, then repack the ramdisk.
set -e
R=/root/sda-boot/rootx
cd "$R/lib"

echo "=== 让 Metal 插件无法被发现（改名，可逆）==="
[ -d RedwoodMetal.bundle ] && mv RedwoodMetal.bundle RedwoodMetal.bundle.off
[ -f libredwoodmetal.dylib ] && mv libredwoodmetal.dylib libredwoodmetal.dylib.off
ls -la | grep -i redwoodmetal || true

echo "=== 标记 ==="
printf 'no-metal-bundle\nbuilt %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$R/etc/metal_build"
cat "$R/etc/metal_build"

echo "=== 打包 ramdisk ==="
cd /root/dipper-xnu/work/hackios
python3 tools/apfs/mkapfs.py -z --plain fw -o /root/sda-boot/root-metal.apfs "redwood=$R" 2>&1 | tail -3
ls -la /root/sda-boot/root-metal.apfs
sha256sum /root/sda-boot/root-metal.apfs
cp /root/sda-boot/root-metal.apfs /mnt/c/tmp_apfs/ramdisk-nometal.apfs
echo done
