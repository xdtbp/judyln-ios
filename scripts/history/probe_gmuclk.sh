#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2 || exit 1

echo "==================== mi8gpu_gmuclk 的作用 ===================="
grep -n "gmuclk" bsd/dev/mi8_adreno.c | head -20
echo "---- 上下文 ----"
N=$(grep -n "gmuclk" bsd/dev/mi8_adreno.c | head -1 | cut -d: -f1)
[ -n "$N" ] && sed -n "$((N-25)),$((N+40))p" bsd/dev/mi8_adreno.c

echo
echo "==================== 参考项目 cmdline（设备验证记录）===================="
grep -oE "\"cmdline\"[^,]*" /mnt/d/DL/refs/dipper-xnu-main/dipper-xnu-main/docs/device-validation-20261030.json 2>/dev/null | head -3
grep -oE "gpu=1[^\"]*" /mnt/d/DL/refs/dipper-xnu-main/dipper-xnu-main/docs/*.md /mnt/d/DL/refs/dipper-xnu-main/dipper-xnu-main/docs/*.json 2>/dev/null | head -5
