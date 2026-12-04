#!/bin/bash
M=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/BUILD/obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837
echo "=== 新内核 ==="
ls -la "$M"
echo "--- 前 16 字节 ---"
xxd -l 16 "$M"
echo
echo "=== 找旧的 kernel macho ==="
find /root/dipper-xnu /root/sda-boot /root/hackios -name 'kernel*.macho' 2>/dev/null | head -10
echo
echo "=== 找打包脚本 mkpayload.py ==="
ls /root/dipper-xnu/work/hackios/xnuloader/mkpayload.py 2>/dev/null && python3 /root/dipper-xnu/work/hackios/xnuloader/mkpayload.py --help 2>&1 | head -20
