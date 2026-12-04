#!/bin/bash
K=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/BUILD/obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837
echo "=== 新内核 ==="
ls -la "$K"
sha256sum "$K" | cut -c1-16
echo "=== 面包屑字符串 ==="
strings -a "$K" | grep -aE 'stage: %llu|holds the stages|first line of C'
echo "=== psci 格式串（应仍是 'CPU_ON at %#llx (physical), waiting %d s'） ==="
strings -a "$K" | grep -a 'CPU_ON'
echo "=== loader.efi 提示 ==="
strings -a /root/dipper-xnu/work/hackios/xnuloader/loader.efi | grep -aE 'holds the stages|first line of C'
