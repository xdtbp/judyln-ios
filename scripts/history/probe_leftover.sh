#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "===== 被移除文件的符号残留位置（精确）====="
for sym in redwood_wifi_init redwood_camera_init redwood_adsp_init redwood_sound_dsp_up redwood_speaker_init redwood_goodix_init; do
  echo "--- $sym ---"
  grep -rn "$sym" bsd iokit osfmk 2>/dev/null | grep -vE "\.before-|BUILD"
done
echo ""
echo "===== redwood_adsp_apr 的定义位置（adsp 已删，是否还有定义）====="
grep -rn "redwood_adsp_apr\b" bsd iokit osfmk 2>/dev/null | grep -vE "\.before-|BUILD" | grep -E "void|bool|int|static|^.*:[0-9]+:(redwood_adsp_apr)" | head
echo ""
echo "===== loader_return.c 420-435（quiesce 调用段）====="
sed -n '420,435p' osfmk/arm64/loader_return.c
