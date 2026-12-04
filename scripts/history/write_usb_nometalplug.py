import struct, hashlib, os, shutil

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'
RAM = r'C:/tmp_apfs/ramdisk-nometal.apfs'

cur = os.path.join(USB, 'payload.bin')
d = open(cur, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58

entries, order = {}, []
off = 8
while off < 8 + s:
    n, sz, a = struct.unpack_from('<16sII', d, off)
    n = n.split(b'\x00')[0].decode()
    off += 24
    if not n:
        break
    entries[n] = d[off:off + sz]
    order.append(n)
    off += sz
    off += (-sz) % 16

ram = open(RAM, 'rb').read()
print('old ramdisk', hashlib.sha256(entries['ramdisk']).hexdigest()[:16],
      '-> new', hashlib.sha256(ram).hexdigest()[:16])
entries['ramdisk'] = ram

# cmdline unchanged: one variable at a time
cmd = entries['cmdline'].rstrip(b'\x00').decode()
print('cmdline (%d bytes):' % len(cmd), cmd[-58:])

body = b''
for n in order:
    body += struct.pack('<16sII', n.encode(), len(entries[n]), 0) + entries[n] + b'\x00' * (-len(entries[n]) % 16)
body += b'\x00' * 24
out = struct.pack('<II', 0x50554E58, len(body)) + body

# keep the previous one for rollback on the stick
prev = os.path.join(USB, 'payload-metal-on.bin')
if not os.path.exists(prev):
    shutil.copyfile(os.path.join(OUT, 'payload-blittime-safe.bin'), prev) if os.path.exists(os.path.join(OUT, 'payload-blittime-safe.bin')) else None

p = os.path.join(USB, 'payload.bin')
with open(p, 'wb', buffering=0) as f:
    f.write(out)
    os.fsync(f.fileno())
assert open(p, 'rb').read() == out, 'read back differs'

shutil.copyfile(p, os.path.join(OUT, 'payload-nometal-%s.bin' % hashlib.sha256(out).hexdigest()[:8]))
print('payload.bin %d bytes, sha %s  (read back ok)' % (len(out), hashlib.sha256(out).hexdigest()[:16]))
