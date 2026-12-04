#!/bin/bash
set -e
R=/root/sda-boot/rootx
# 构建标记：下次开机在 /redwood 目录列表里能直接看到
printf 'profile-default-1\nbuilt %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$R/etc/metal_build"
cat "$R/etc/metal_build"
echo "=== 重打包 ramdisk ==="
cd /root/dipper-xnu/work/hackios
python3 tools/apfs/mkapfs.py -z --plain fw -o /root/sda-boot/root-metal.apfs "redwood=$R" 2>&1 | tail -2
cp /root/sda-boot/root-metal.apfs /mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/root-metal.apfs
ls -la /root/sda-boot/root-metal.apfs
sha256sum /root/sda-boot/root-metal.apfs
