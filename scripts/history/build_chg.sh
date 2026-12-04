#!/bin/bash
set -e
SRC=/mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/drivers/JudylnStage/JudylnStage.c
DST=/root/edk2/JudylnSd/Driver/JudylnStage/JudylnStage.c
cp "$SRC" "$DST"
rm -rf /root/edk2/Build/JudylnSd/RELEASE_GCC5/AARCH64/JudylnSd/Driver/JudylnStage
cd /root/edk2
export GCC5_AARCH64_PREFIX=aarch64-linux-gnu-
source edksetup.sh > /dev/null 2>&1
build -p JudylnSd/pkg/JudylnSd.dsc -a AARCH64 -t GCC5 -b RELEASE -n 8 2>&1 | grep -E "error|Error|warning: unused|Failed|Done|Building" | tail -25
echo "--- 产物 ---"
ls -la /root/edk2/Build/JudylnSd/RELEASE_GCC5/AARCH64/JudylnSd/Driver/JudylnStage/JudylnStage/DEBUG/JudylnStage.efi 2>&1
sha256sum /root/edk2/Build/JudylnSd/RELEASE_GCC5/AARCH64/JudylnSd/Driver/JudylnStage/JudylnStage/DEBUG/JudylnStage.efi 2>/dev/null | cut -c1-16
