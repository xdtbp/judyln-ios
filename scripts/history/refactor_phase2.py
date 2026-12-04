#!/usr/bin/env python3
# 第二阶段：修复重构遗留 + 移除 mic + 清理引用 + cpufreq 加 SoC 守卫
import os, re

ROOT = '/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2'
DEV = os.path.join(ROOT, 'bsd', 'dev')
FILES = os.path.join(ROOT, 'bsd', 'conf', 'files')
LR = os.path.join(ROOT, 'osfmk', 'arm64', 'loader_return.c')
IN_H = os.path.join(ROOT, 'bsd', 'sys', 'redwood_input.h')
AU_H = os.path.join(ROOT, 'bsd', 'sys', 'redwood_audio.h')
CPUF = os.path.join(DEV, 'redwood_cpufreq.c')

def read(p):
    return open(p, encoding='utf-8', errors='surrogateescape').read()
def write(p, s):
    open(p, 'w', encoding='utf-8', errors='surrogateescape').write(s)

# ---- 1. files 更新重命名文件名 ----
print("=== 1. files 文件名更新 ===")
s = read(FILES)
for old, new in [('redwood_buttons.c', 'mi8_buttons.c'),
                 ('redwood_haptic.c', 'mi8_haptic.c'),
                 ('redwood_torch.c', 'mi8_torch.c'),
                 ('redwood_sw49410.c', 'judyln_sw49410.c')]:
    if old in s:
        s = s.replace('bsd/dev/' + old, 'bsd/dev/' + new)
        print(f"  {old} -> {new}")
    else:
        print(f"  [warn] files 未找到 {old}")
write(FILES, s)

# ---- 2. 移除 mic.c ----
print("=== 2. 移除 mic.c ===")
mic = os.path.join(DEV, 'redwood_mic.c')
if os.path.exists(mic):
    os.remove(mic)
    print("  删除 redwood_mic.c")
# files 里删 mic 声明
s = read(FILES)
s2 = re.sub(r'[ \t]*bsd/dev/redwood_mic\.c\s+standard\n?', '', s)
if s2 != s:
    write(FILES, s2)
    print("  删除 files 里 redwood_mic.c 行")

# ---- 3. loader_return.c 清理 ----
print("=== 3. loader_return.c 清理 ===")
s = read(LR)
# extern 声明
for sym in ['redwood_wifi_stop', 'redwood_wifi_quiesce', 'redwood_adsp_stop',
            'redwood_adsp_quiesce', 'redwood_camera_quiesce', 'redwood_mic_quiesce']:
    s, n = re.subn(r'[ \t]*extern void ' + sym + r'\(void\);[ \t]*\n', '', s)
    if n: print(f"  删 extern {sym} x{n}")
# 调用（含注释的整行）
for sym in ['redwood_wifi_quiesce', 'redwood_adsp_quiesce', 'redwood_camera_quiesce',
            'redwood_mic_quiesce', 'redwood_wifi_stop', 'redwood_adsp_stop']:
    s, n = re.subn(r'[ \t]*' + sym + r'\(\);.*\n', '', s)
    if n: print(f"  删调用 {sym} x{n}")
write(LR, s)

# ---- 4. 头文件 extern 清理 ----
print("=== 4. 头文件 extern 清理 ===")
# redwood_input.h
s = read(IN_H)
for sym in ['redwood_goodix_init', 'redwood_wifi_init', 'redwood_adsp_init',
            'redwood_wifi_stop', 'redwood_wifi_quiesce']:
    s, n = re.subn(r'[ \t]*void ' + sym + r'\(void\);.*\n', '', s)
    if n: print(f"  input.h 删 {sym} x{n}")
write(IN_H, s)

# redwood_audio.h
s = read(AU_H)
# 单行声明
for sym in ['redwood_speaker_init', 'redwood_camera_init', 'redwood_camera_quiesce',
            'redwood_adsp_apr_events', 'redwood_adsp_fw_file', 'redwood_adsp_fw_free',
            'redwood_sound_dsp_up', 'redwood_sound_dsp_down', 'redwood_sound_quiesce',
            'redwood_audio_dsp_memory_put', 'redwood_adsp_apr_events_second',
            'redwood_mic_dsp_up', 'redwood_mic_dsp_down']:
    s, n = re.subn(r'[ \t]*(void|bool|const uint8_t \*) ' + sym + r'\([^;]*;[ \t]*\n', '', s)
    if n: print(f"  audio.h 删 {sym} x{n}")
# 多行声明 adsp_apr（跨行到分号）
s, n = re.subn(r'[ \t]*bool redwood_adsp_apr\([^;]*;[\t ]*\n', '', s)
if n: print(f"  audio.h 删 redwood_adsp_apr x{n}")
# audio_dsp_memory（可能单行）
s, n = re.subn(r'[ \t]*bool redwood_audio_dsp_memory\([^;]*;[\t ]*\n', '', s)
if n: print(f"  audio.h 删 redwood_audio_dsp_memory x{n}")
write(AU_H, s)

# ---- 5. cpufreq 加 SoC 守卫 ----
print("=== 5. cpufreq 加 SoC 守卫 ===")
s = read(CPUF)
anchor = '#define EPSS_PHYS               0x18591000UL'
guard_def = '''#define REDWOOD_SOC_BASE        0x00400000ul   /* where the loader says redwood's peripherals begin; anything else is not this phone */

extern vm_offset_t pe_arm_get_soc_base_phys(void);

#define EPSS_PHYS               0x18591000UL'''
if 'REDWOOD_SOC_BASE' not in s:
    s = s.replace(anchor, guard_def, 1)
    print("  加 REDWOOD_SOC_BASE 定义 + pe_arm_get_soc_base_phys extern")
else:
    print("  [skip] REDWOOD_SOC_BASE 已存在")

# cpufreq_init 开头加守卫
old_init = '''redwood_cpufreq_init(void)
{
\tconst ml_topology_info_t *topology = ml_get_topology_info();'''
new_init = '''redwood_cpufreq_init(void)
{
\tconst ml_topology_info_t *topology;

\tif (pe_arm_get_soc_base_phys() != REDWOOD_SOC_BASE) {
\t\treturn;                                 /* not the POCO X5 Pro: nothing here is this phone's */
\t}
\ttopology = ml_get_topology_info();'''
if 'redwood_cpufreq_init(void)' in s and 'not the POCO X5 Pro: nothing here is this phone' not in s:
    assert old_init in s, 'cpufreq_init anchor 不匹配'
    s = s.replace(old_init, new_init, 1)
    print("  cpufreq_init 加守卫")
else:
    print("  [skip] cpufreq_init 守卫已加或锚点不匹配")

# ddr_quiesce 开头加守卫
old_ddr = '''redwood_ddr_quiesce(void)
{
\tuint32_t address[2] = { ddr_mc0, ddr_sh0 };'''
new_ddr = '''redwood_ddr_quiesce(void)
{
\tuint32_t address[2];

\tif (pe_arm_get_soc_base_phys() != REDWOOD_SOC_BASE) {
\t\treturn;                                 /* not the POCO X5 Pro: nothing here is this phone's */
\t}
\taddress[0] = ddr_mc0; address[1] = ddr_sh0;'''
if 'redwood_ddr_quiesce(void)' in s and 'not the POCO X5 Pro: nothing here is this phone' not in s:
    assert old_ddr in s, 'ddr_quiesce anchor 不匹配'
    s = s.replace(old_ddr, new_ddr, 1)
    print("  ddr_quiesce 加守卫")
else:
    print("  [skip] ddr_quiesce 守卫已加或锚点不匹配")

write(CPUF, s)

print("\n=== 第二阶段完成 ===")
