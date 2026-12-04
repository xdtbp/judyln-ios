#!/usr/bin/env python3
# 清理 audio.h 残留的已删文件声明
import os, re

ROOT = '/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2'
AU_H = os.path.join(ROOT, 'bsd', 'sys', 'redwood_audio.h')

s = open(AU_H, encoding='utf-8', errors='surrogateescape').read()

# 删除包含这些前缀的声明行（不误伤 redwood_guard_/redwood_audio_/mi8_）
prefixes = ['redwood_speaker_', 'redwood_camera_', 'redwood_adsp_fw_file',
            'redwood_sound_dsp_', 'redwood_sound_quiesce', 'redwood_mic_dsp_']
for p in prefixes:
    s, n = re.subn(r'[ \t]*(?:void|bool|uint32_t|const uint8_t \*)[ \t]+' + re.escape(p) + r'[a-z_]*\([^\n]*\n', '', s)
    if n:
        print(f"  删 {p}* x{n}")

# 精确删除注释块
blocks = [
    "/*\n * The phone's speakers (bsd/dev/redwood_speaker.c): its two Awinic amplifiers, set up as\n * Android's driver sets them up, from Android's own configuration file (see there).\n */\n",
    "/* the amplifiers' own temperature and battery voltage read (every second while they play): the reduction they call for */\n",
    "/* the microphones' part of the memory the DSP sees (redwood_sound.c): false if it cannot be had; given back with _put() */\n",
    "/* boot-arg rec_sound_mic=1: the recording (rec_sound=N) has what the microphone hears (given with redwood_audio_record_fed()) */\n",
]
for b in blocks:
    if b in s:
        s = s.replace(b, '', 1)
        print(f"  删注释块: {b.splitlines()[0][:40]}...")

open(AU_H, 'w', encoding='utf-8', errors='surrogateescape').write(s)

# 验证残留
print("\n=== 残留检查 ===")
for sym in ['redwood_speaker', 'redwood_camera', 'redwood_adsp', 'redwood_sound', 'redwood_mic_']:
    n = s.count(sym)
    if n:
        print(f"  [残留] {sym}: {n} 处")
        for line in s.split('\n'):
            if sym in line:
                print(f"    {line[:100]}")
print("=== 完成 ===")
