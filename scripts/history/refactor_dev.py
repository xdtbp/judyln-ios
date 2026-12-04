#!/usr/bin/env python3
# 重构 bsd/dev：重命名 SDM845 驱动正名 + 移除纯 SM6375 驱动
import os, re, sys

ROOT = '/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2'
DEV = os.path.join(ROOT, 'bsd', 'dev')
FILES = os.path.join(ROOT, 'bsd', 'conf', 'files')

# 源码文件扩展名（参与符号替换）
SRC_EXTS = ('.c', '.h', '.cpp', '.s')

# A. 重命名映射：旧前缀 -> 新前缀
RENAMES = [
    ('redwood_buttons',  'mi8_buttons'),
    ('redwood_haptic',   'mi8_haptic'),
    ('redwood_torch',    'mi8_torch'),
    ('redwood_sw49410',  'judyln_sw49410'),
]

# B. 移除的文件（纯 SM6375，无 loader_return 依赖）
REMOVE_FILES = [
    'redwood_wifi.c', 'redwood_camera.c', 'redwood_adsp.c',
    'redwood_sound.c', 'redwood_speaker.c', 'redwood_goodix.c',
]

def walk_sources():
    for dirpath, dirnames, filenames in os.walk(ROOT):
        # 跳过构建产物和备份
        if 'BUILD' in dirpath or '.before-' in dirpath:
            dirnames[:] = [d for d in dirnames if d != 'BUILD']
            continue
        dirnames[:] = [d for d in dirnames if 'BUILD' not in d and '.before-' not in d]
        for fn in filenames:
            if fn.endswith(SRC_EXTS):
                yield os.path.join(dirpath, fn)

# ---- A1. 符号替换（全源码树，排除 BUILD 和 .before-* 备份）----
print("=== A1. 符号替换 ===")
changed = {}
for old, new in RENAMES:
    for path in walk_sources():
        try:
            s = open(path, encoding='utf-8', errors='surrogateescape').read()
        except Exception:
            continue
        if old not in s:
            continue
        n = s.count(old)
        s2 = s.replace(old, new)
        open(path, 'w', encoding='utf-8', errors='surrogateescape').write(s2)
        changed[path] = changed.get(path, 0) + n
        print(f"  {os.path.relpath(path, ROOT)}: {n} x {old}->{new}")

# ---- A2. 文件重命名 ----
print("=== A2. 文件重命名 ===")
for old, new in RENAMES:
    oldf = os.path.join(DEV, old + '.c')
    newf = os.path.join(DEV, new + '.c')
    if os.path.exists(oldf):
        os.rename(oldf, newf)
        print(f"  {old}.c -> {new}.c")
    else:
        print(f"  [skip] {old}.c 不存在")

# ---- B. 移除文件 + 调用点 ----
print("=== B. 移除 SM6375 文件 ===")
for fn in REMOVE_FILES:
    p = os.path.join(DEV, fn)
    if os.path.exists(p):
        os.remove(p)
        print(f"  删除 {fn}")
    else:
        print(f"  [skip] {fn} 不存在")

# 删除 files 里的声明行
print("=== B. 删除 files 声明 ===")
lines = open(FILES, encoding='utf-8', errors='surrogateescape').read().split('\n')
out = []
removed_files_lines = 0
for ln in lines:
    if any(('bsd/dev/' + f[:-2]) in ln for f in REMOVE_FILES):
        removed_files_lines += 1
        print(f"  删除 files 行: {ln.strip()}")
        continue
    out.append(ln)
open(FILES, 'w', encoding='utf-8', errors='surrogateescape').write('\n'.join(out))
print(f"  files 共删除 {removed_files_lines} 行")

# 删除 redwood_input.c 里的 init 调用
print("=== B. 删除 redwood_input.c 里的调用 ===")
ip = os.path.join(DEV, 'redwood_input.c')
s = open(ip, encoding='utf-8', errors='surrogateescape').read()
for sym in ['redwood_goodix_init()', 'redwood_adsp_init()', 'redwood_wifi_init()']:
    if sym in s:
        # 删除整行（含前导空白和换行）
        s = re.sub(r'[ \t]*' + re.escape(sym) + r';?\n', '', s, count=1)
        print(f"  删除 input.c 调用: {sym}")
    else:
        print(f"  [warn] input.c 未找到 {sym}")
open(ip, 'w', encoding='utf-8', errors='surrogateescape').write(s)

# 删除 redwood_audio.c 里的 init 调用
print("=== B. 删除 redwood_audio.c 里的调用 ===")
ap = os.path.join(DEV, 'redwood_audio.c')
s = open(ap, encoding='utf-8', errors='surrogateescape').read()
for sym in ['redwood_speaker_init()', 'redwood_camera_init()']:
    if sym in s:
        s = re.sub(r'[ \t]*' + re.escape(sym) + r';?\n', '', s, count=1)
        print(f"  删除 audio.c 调用: {sym}")
    else:
        print(f"  [warn] audio.c 未找到 {sym}")
open(ap, 'w', encoding='utf-8', errors='surrogateescape').write(s)

print("\n=== 完成 ===")
