#!/bin/bash
python3 - <<'PY'
import struct, hashlib, os, glob
def entries(path):
    d = open(path,'rb').read()
    m, s = struct.unpack_from('<II', d, 0)
    off = 8
    res = {}
    while off < 8 + s:
        n, sz, addr = struct.unpack_from('<16sII', d, off)
        n = n.split(b'\0')[0].decode()
        off += 24
        if not n: break
        res[n] = (hashlib.sha256(d[off:off+sz]).hexdigest()[:16], sz)
        off += sz; off += (-sz) % 16
    return res

paths = [
  ('USB-now(gate)', '/mnt/c/tmp_apfs/payload_now.bin'),
  ('before-gate',   '/mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/payload-before-gate.bin'),
]
for f in glob.glob('/mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/payload*.bin'):
    paths.append((os.path.basename(f), f))
for name, p in paths:
    if not os.path.exists(p):
        print(name, 'MISSING', p); continue
    try:
        e = entries(p)
        print(f"{name:28s} kernel={e.get('kernel')} ramdisk={e.get('ramdisk')} cmdline={e.get('cmdline')}")
    except Exception as ex:
        print(name, 'ERR', ex)
PY
echo
echo "=== out/ 里的内核产物 ==="
ls -la /root/dipper-xnu/work/hackios/out/ 2>/dev/null | head -40
