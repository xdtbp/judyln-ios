#!/bin/bash
python3 - <<'PY'
import struct, hashlib, os

def get_entry(path, name):
    d = open(path,'rb').read()
    m, s = struct.unpack_from('<II', d, 0)
    off = 8
    while off < 8 + s:
        n, sz, addr = struct.unpack_from('<16sII', d, off)
        n = n.split(b'\0')[0].decode()
        off += 24
        if not n: break
        if n == name:
            return d[off:off+sz]
        off += sz; off += (-sz) % 16
    return None

base = '/mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/'
a = get_entry(base+'payload-big6.bin', 'kernel')      # 6 核成功版 435659f
b = get_entry('/mnt/c/tmp_apfs/payload_now.bin', 'kernel')  # 当前版 ce872e
print('big6  ', len(a), hashlib.sha256(a).hexdigest()[:16])
print('now   ', len(b), hashlib.sha256(b).hexdigest()[:16])
n = min(len(a), len(b))
diffs = []
i = 0
while i < n:
    if a[i] != b[i]:
        j = i
        while j < n and a[j] != b[j]:
            j += 1
        diffs.append((i, j))
        i = j
    else:
        i += 1
print('差异区间数:', len(diffs))
for (s0, e0) in diffs[:40]:
    print(f'  off {s0}..{e0} ({e0-s0} B)')
    print('    big6:', a[s0:e0][:120])
    print('    now :', b[s0:e0][:120])
if len(a) != len(b):
    print('长度差:', len(b)-len(a))
    print('尾部 now :', b[n:][:120])
PY
echo
echo "=== loader.c 3600-3700（挂死判定） ==="
sed -n '3600,3700p' /root/dipper-xnu/work/hackios/xnuloader/loader.c
