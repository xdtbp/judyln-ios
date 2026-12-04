#!/bin/bash
python3 - <<'PY'
import struct, hashlib, os
def get_entry(path, name):
    d = open(path,'rb').read()
    m, s = struct.unpack_from('<II', d, 0)
    off = 8
    while off < 8 + s:
        n, sz, addr = struct.unpack_from('<16sII', d, off)
        n = n.split(b'\0')[0].decode(); off += 24
        if not n: break
        if n == name: return d[off:off+sz]
        off += sz; off += (-sz) % 16
    return None
base='/mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/'
for f in ['payload-gpu-iovadiag.bin','payload-gpu-writescan.bin','payload-gpu-badib.bin','payload-gpu-faultib.bin','payload-big6.bin','payload_now.bin']:
    p = '/mnt/c/tmp_apfs/payload_now.bin' if f=='payload_now.bin' else base+f
    if not os.path.exists(p): print(f,'MISSING'); continue
    k = get_entry(p,'kernel')
    open('/tmp/k_'+f.replace('.bin','')+'.bin','wb').write(k)
    magic = k[:4]
    print(f"{f:28s} size={len(k)} magic={magic!r} sha={hashlib.sha256(k).hexdigest()[:16]}")
PY
echo
echo "=== file 类型 ==="
file /tmp/k_payload-gpu-faultib.bin 2>/dev/null
file /tmp/k_payload-big6.bin 2>/dev/null
