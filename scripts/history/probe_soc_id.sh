#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev
for f in redwood_cpufreq redwood_adreno redwood_wifi redwood_camera redwood_adsp redwood_sw49410 redwood_battery redwood_input redwood_buttons redwood_haptic redwood_torch redwood_ufs redwood_audio redwood_sound redwood_net redwood_qmi; do
  echo "===== $f.c ($(wc -l < "$f.c" 2>/dev/null) 行) ====="
  head -6 "$f.c" 2>/dev/null
done
