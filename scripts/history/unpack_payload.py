import struct, hashlib, os

d = open('/mnt/c/tmp_apfs/payload.bin', 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)
print('payload size', len(d), 'sha', hashlib.sha256(d).hexdigest()[:16])

off = 8
outdir = '/tmp/payload_entries'
os.makedirs(outdir, exist_ok=True)
while off < 8 + s:
    n, sz, addr = struct.unpack_from('<16sII', d, off)
    n = n.split(b'\0')[0].decode()
    off += 24
    if not n:
        break
    blob = d[off:off + sz]
    print('entry', n, 'size', sz, 'addr', hex(addr), 'sha', hashlib.sha256(blob).hexdigest()[:12])
    open(os.path.join(outdir, n), 'wb').write(blob)
    off += sz
    off += (-sz) % 16

print('cmdline:', open(os.path.join(outdir, 'cmdline'), 'rb').read().rstrip(b'\0').decode())
