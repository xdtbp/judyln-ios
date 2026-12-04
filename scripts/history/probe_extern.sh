#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "===== loader_return.c 里所有对已删除文件的引用（wifi/adsp/camera/mic）====="
grep -n "redwood_wifi_stop\|redwood_wifi_quiesce\|redwood_adsp_stop\|redwood_adsp_quiesce\|redwood_camera_quiesce\|redwood_mic_quiesce" osfmk/arm64/loader_return.c
echo ""
echo "===== 头文件里所有被删文件的 extern ====="
grep -n "redwood_wifi_init\|redwood_wifi_quiesce\|redwood_wifi_stop\|redwood_adsp_init\|redwood_adsp_quiesce\|redwood_adsp_apr\|redwood_camera_init\|redwood_camera_quiesce\|redwood_sound_dsp_up\|redwood_speaker_init\|redwood_goodix_init\|redwood_mic_quiesce\|redwood_mic_dsp" bsd/sys/redwood_input.h bsd/sys/redwood_audio.h
echo ""
echo "===== redwood_input.h 全文行数 ====="
wc -l bsd/sys/redwood_input.h bsd/sys/redwood_audio.h
