#!/usr/bin/env python3
# 恢复 wifi.c 相关删除（files / input.c / loader_return.c / input.h）
import os

ROOT = '/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2'
FILES = os.path.join(ROOT, 'bsd', 'conf', 'files')
IN_C = os.path.join(ROOT, 'bsd', 'dev', 'redwood_input.c')
LR = os.path.join(ROOT, 'osfmk', 'arm64', 'loader_return.c')
IN_H = os.path.join(ROOT, 'bsd', 'sys', 'redwood_input.h')

def read(p): return open(p, encoding='utf-8', errors='surrogateescape').read()
def write(p, s): open(p, 'w', encoding='utf-8', errors='surrogateescape').write(s)

# 1. files 加回 redwood_wifi.c
s = read(FILES)
if 'bsd/dev/redwood_wifi.c' not in s:
    s = s.replace('bsd/dev/redwood_apple80211.c\tstandard\n',
                  'bsd/dev/redwood_apple80211.c\tstandard\nbsd/dev/redwood_wifi.c\tstandard\n', 1)
    print("files 加回 redwood_wifi.c")
else:
    print("files 已有 redwood_wifi.c")

# 2. input.c 恢复 redwood_wifi_init()
s = read(IN_C)
old = '\tredwood_adreno_init();\n}'
if 'redwood_wifi_init()' not in s:
    assert old in s, 'input.c anchor 不匹配'
    s = s.replace(old, '\tredwood_adreno_init();\n\tredwood_wifi_init();\n}', 1)
    print("input.c 恢复 redwood_wifi_init()")
else:
    print("input.c 已有 redwood_wifi_init()")
write(IN_C, s)

# 3. loader_return.c 恢复
s = read(LR)
# extern
if 'extern void redwood_wifi_stop' not in s:
    s = s.replace('extern void redwood_adreno_minute(void);\n',
                  'extern void redwood_adreno_minute(void);\nextern void redwood_wifi_stop(void);\nextern void redwood_wifi_quiesce(void);\n', 1)
    print("loader_return.c 恢复 wifi extern")
# quiesce 调用
if '\tredwood_wifi_quiesce();' not in s:
    s = s.replace('loader_log_puts("return: wifi\\n");\n',
                  'loader_log_puts("return: wifi\\n");\n\tredwood_wifi_quiesce();         /* the Wi-Fi DSP, if it still runs (a panic), is not left to itself */\n', 1)
    print("loader_return.c 恢复 wifi_quiesce 调用")
# stop 调用段1（if !as_panic）
old1 = '\t\tredwood_adreno_stop();          /* a GPU kept for the system is given back while there is a thread to wait in */\n'
if 'redwood_wifi_stop()' not in s:
    s = s.replace(old1, old1 + '\t\tredwood_wifi_stop();            /* and the Wi-Fi DSP, if it runs, shut down */\n', 1)
    print("loader_return.c 恢复 wifi_stop 调用段1")
# stop 调用段2（loader_stop_poll）
old2 = '\t\tredwood_adreno_stop();\n\t\tloader_return();\n'
if s.count('redwood_wifi_stop()') < 2:
    s = s.replace(old2, '\t\tredwood_adreno_stop();\n\t\tredwood_wifi_stop();\n\t\tloader_return();\n', 1)
    print("loader_return.c 恢复 wifi_stop 调用段2")
write(LR, s)

# 4. input.h 恢复 wifi 3 个声明
s = read(IN_H)
if 'void redwood_wifi_init(void);' not in s:
    s = s.replace('void redwood_adreno_minute(void);       /* once a minute: a line about how warm the GPU is, if it is in use */\n',
                  'void redwood_adreno_minute(void);       /* once a minute: a line about how warm the GPU is, if it is in use */\n'
                  'void redwood_wifi_init(void);           /* boot-arg wifi=1: the phone\'s Wi-Fi; wifi_step=N: the first N steps of it */\n'
                  'void redwood_wifi_stop(void);           /* where a run ends in order: the Wi-Fi DSP, if it was started, shut down */\n', 1)
    print("input.h 恢复 wifi_init/stop 声明")
if 'void redwood_wifi_quiesce(void);' not in s:
    s = s.replace('int redwood_wifi_say(const char *format, ...) __printflike(1, 2);      /* a line of the Wi-Fi steps\' log */\n',
                  'int redwood_wifi_say(const char *format, ...) __printflike(1, 2);      /* a line of the Wi-Fi steps\' log */\n'
                  'void redwood_wifi_quiesce(void);        /* on the way back to the loader: the Wi-Fi DSP, if it still runs, shut down */\n', 1)
    print("input.h 恢复 wifi_quiesce 声明")
write(IN_H, s)

print("\n=== 恢复完成 ===")
