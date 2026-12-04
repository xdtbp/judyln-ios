#!/bin/bash
set -e
R=/root/sda-boot/rootx
echo "=== rootx/lib 中的 metal 相关 ==="
ls -la "$R/lib/libredwoodmetal.dylib" "$R/lib/libredwoodair.dylib" "$R/lib/RedwoodMetal.bundle" "$R/bin/air_run"
echo
echo "=== 打包 ramdisk ==="
cd /root/dipper-xnu/work/hackios
python3 tools/apfs/mkapfs.py -z --plain fw -o /root/sda-boot/root-metal.apfs "redwood=$R" 2>&1 | tail -6
echo "exit=$?"
ls -la /root/sda-boot/root-metal.apfs
