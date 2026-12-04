#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
echo "=== 'waiting for the picture' 出处 ==="
grep -rn "waiting for the picture\|handing the commands\|making textures\|had to be copied\|after 30 frames" userland/src/ 2>/dev/null | head
echo
echo "=== eagl / redwood-gl 文件 ==="
ls userland/src/ | grep -iE "eagl|redwood-gl|redwoodgl|gl\."
echo
echo "=== GPU 时钟 / GMU 时钟代码 (mi8_adreno.c) ==="
grep -nE "gmuclk|clk|freq|gpu_freq|hfi.*freq|GMU.*freq|perflevel|power_level" xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c 2>/dev/null | head -30
