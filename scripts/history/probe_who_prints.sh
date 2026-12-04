#!/bin/bash
set -e
cd /tmp
python3 /tmp/unpack_now.py >/dev/null 2>&1 || true
python3 - <<'PY'
import struct, hashlib, os
d = open('/mnt/c/tmp_apfs/payload_now.bin','rb').read()
m, s = struct.unpack_from('<II', d, 0)
off = 8
outdir = '/tmp/pe'
os.makedirs(outdir, exist_ok=True)
while off < 8 + s:
    n, sz, addr = struct.unpack_from('<16sII', d, off)
    n = n.split(b'\0')[0].decode()
    off += 24
    if not n: break
    open(os.path.join(outdir, n), 'wb').write(d[off:off+sz])
    off += sz; off += (-sz) % 16
print('unpacked ok')
PY
K=/tmp/pe/kernel
echo "=== kernel size ==="; ls -la "$K"
echo
echo "=== kernel: psci: 打印行 ==="
strings -a "$K" | grep -E 'psci: ' | head -20
echo
echo "=== kernel: CPU_ON / HVC 相关 ==="
strings -a "$K" | grep -iE 'CPU_ON|HVC' | head -20
echo
echo "=== loader.efi (USB) ==="
ls -la /mnt/g/loader.efi
strings -a /mnt/g/loader.efi | grep -iE 'psci|CPU_ON' | head -20
