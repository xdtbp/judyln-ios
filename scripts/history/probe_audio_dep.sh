#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "===== redwood_audio.c 330-354（init 函数完整）====="
sed -n '330,354p' bsd/dev/redwood_audio.c
echo ""
echo "===== audio_recording_init / redwood_virtio_sound_init 定义位置 ====="
grep -rn "audio_recording_init\|redwood_virtio_sound_init" bsd/dev/*.c | grep -vE "\.before-" | grep -E "^(.*):(void|static|int|bool)" | head
grep -rln "audio_recording_init" bsd/dev/*.c | grep -vE "\.before-"
echo ""
echo "===== redwood_audio.c 里对 mic 的引用 ====="
grep -n "redwood_mic\|mic_" bsd/dev/redwood_audio.c | head
