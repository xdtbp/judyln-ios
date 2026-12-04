#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c
echo "=== 行数 ==="
wc -l "$F"
echo
echo "=== 启动/注册/门控 boot-arg ==="
grep -nE "PE_parse_boot_argn|mi8gpu_init|mi8_gpu_kept|redwood_gpu_ready|the GPU STAYS|THE GPU IS NOT STARTED|mi8gpu_step" "$F" | head -40
echo
echo "=== 固件加载与尺寸校验 ==="
grep -nE "gmu.bin|sqe.fw|_zap|zap|fw_size|0x8000|0x9000|sqe_builtin|firmware" "$F" | head -50
echo
echo "=== SQE 区域 / FB 窗口 / 频率 ==="
grep -nE "0x10000000|0x10020000|G3D_FB_|FB_WIDTH|FB_HEIGHT|gpu_perf|DCVS|perf =|710000|RETURN" "$F" | head -50
