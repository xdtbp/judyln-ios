#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "===== 1. 旧前缀是否还有残留（排除 .before-* 备份）====="
for old in redwood_buttons redwood_haptic redwood_torch redwood_sw49410; do
  n=$(grep -rn "$old" bsd iokit osfmk 2>/dev/null | grep -vE "\.before-|BUILD" | grep -v "redwood_input" | wc -l)
  echo "  $old 残留: $n 处"
  grep -rn "$old" bsd iokit osfmk 2>/dev/null | grep -vE "\.before-|BUILD" | grep -v "redwood_input" | head -5
done
echo ""
echo "===== 2. 被移除文件的符号是否还有残留引用 ====="
for sym in redwood_wifi_init redwood_camera_init redwood_adsp_init redwood_sound_dsp_up redwood_speaker_init redwood_goodix_init; do
  n=$(grep -rn "$sym" bsd iokit osfmk 2>/dev/null | grep -vE "\.before-|BUILD" | wc -l)
  echo "  $sym 残留: $n 处"
done
echo ""
echo "===== 3. loader_return.c 里 haptic/torch 引用（重命名后）====="
grep -n "mi8_haptic\|mi8_torch" osfmk/arm64/loader_return.c
echo ""
echo "===== 4. mic.c 是否引用 adsp 符号（adsp 已删）====="
grep -n "redwood_adsp\|redwood_apr\|redwood_sound" bsd/dev/redwood_mic.c | head
echo ""
echo "===== 5. 新文件名确认 ====="
ls -la bsd/dev/mi8_buttons.c bsd/dev/mi8_haptic.c bsd/dev/mi8_torch.c bsd/dev/judyln_sw49410.c 2>&1
