#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
echo "=== rw_origin 实现 ==="
grep -n "rw_origin" userland/src/redwoodmetal.m
N=$(grep -n "^rw_origin" userland/src/redwoodmetal.m | head -1 | cut -d: -f1)
if [ -z "$N" ]; then N=$(grep -n "rw_origin(void)" userland/src/redwoodmetal.m | head -1 | cut -d: -f1); fi
echo "line=$N"
sed -n "$((N-8)),$((N+30))p" userland/src/redwoodmetal.m
echo "=== ramdisk bundle 是否含 plugin image ==="
grep -ac "plugin image" /mnt/c/tmp_apfs/vusb/RedwoodMetal
