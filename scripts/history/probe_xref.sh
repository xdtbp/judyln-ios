#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "===== redwood_adreno_stop 定义与引用 ====="
grep -rn "redwood_adreno_stop" bsd/dev iokit osfmk 2>/dev/null | grep -v BUILD
echo ""
echo "===== redwood_ddr_quiesce 定义与引用 ====="
grep -rn "redwood_ddr_quiesce" bsd/dev iokit osfmk 2>/dev/null | grep -v BUILD
echo ""
echo "===== 各 SM6375 候选文件的 init/export 函数全树引用 ====="
for sym in redwood_cpufreq_init redwood_adreno_init redwood_wifi_init redwood_camera_init redwood_adsp_init redwood_sound_init redwood_speaker_init redwood_mic_init redwood_goodix_init redwood_sound_dsp_up; do
  echo "--- $sym ---"
  grep -rn "$sym" bsd/dev iokit osfmk 2>/dev/null | grep -v BUILD
done
