#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "===== redwood_mic.c 行数与导出 ====="
wc -l bsd/dev/redwood_mic.c 2>/dev/null
grep -nE "^void|^bool|^int|redwood_.*_init|redwood_.*\(void\)" bsd/dev/redwood_mic.c 2>/dev/null | head -10
echo ""
echo "===== redwood_mic 符号全树引用 ====="
grep -rn "redwood_mic\|redwood_record\|redwood_capture" bsd/dev iokit osfmk 2>/dev/null | grep -v BUILD | grep -vE "redwood_mic.c:|redwood_camera.c:" | head -15
echo ""
echo "===== redwood_sound.c 导出 ====="
grep -nE "^(void|bool|int) redwood_" bsd/dev/redwood_sound.c | head
echo ""
echo "===== redwood_speaker.c 导出 ====="
grep -nE "^(void|bool|int) redwood_" bsd/dev/redwood_speaker.c | head
echo ""
echo "===== redwood_camera.c 导出 ====="
grep -nE "^(void|bool|int) redwood_" bsd/dev/redwood_camera.c | head
echo ""
echo "===== files 里这 7 个文件的声明行 ====="
grep -nE "redwood_wifi|redwood_camera|redwood_adsp|redwood_sound|redwood_speaker|redwood_mic|redwood_goodix" bsd/conf/files
