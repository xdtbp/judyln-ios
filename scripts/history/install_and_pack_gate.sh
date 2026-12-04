#!/bin/bash
set -e
U=/root/dipper-xnu/work/hackios/userland
R=/root/sda-boot/rootx

echo "=== 1) 装入 rootx ==="
cp "$U/obj/libredwoodmetal.dylib" "$R/lib/"
cp "$U/obj/RedwoodMetal" "$R/lib/RedwoodMetal.bundle/RedwoodMetal"
cp "$U/obj/metal_props" "$R/bin/metal_props"
chmod +x "$R/bin/metal_props"
printf 'origin+gate-2\nbuilt %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$R/etc/metal_build"
ls -la "$R/lib/RedwoodMetal.bundle/RedwoodMetal" "$R/lib/libredwoodmetal.dylib" "$R/bin/metal_props"
cat "$R/etc/metal_build"

echo "=== 2) 打包 ramdisk ==="
cd /root/dipper-xnu/work/hackios
python3 tools/apfs/mkapfs.py -z --plain fw -o /root/sda-boot/root-metal.apfs "redwood=$R" 2>&1 | tail -4
ls -la /root/sda-boot/root-metal.apfs

echo "=== 3) 回读校验 ==="
rm -rf /tmp/verifyroot && mkdir -p /tmp/verifyroot
python3 - <<'PY'
import subprocess, sys
PY
echo "(7z 在 Windows 侧做，脚本只报告大小与 sha)"
sha256sum /root/sda-boot/root-metal.apfs
