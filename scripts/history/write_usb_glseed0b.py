import struct, hashlib, os, shutil

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'

d = open(os.path.join(USB, 'payload.bin'), 'rb').read()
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

base = entries['cmdline'].rstrip(b'\x00').decode()
print('now (%d bytes): %s' % (len(base), base[-56:]))
words = [w for w in base.split() if not w.startswith(('glseed=', 'fb_flip='))]


def build(name, extra):
    cmd = ' '.join(words + extra)
    assert len(cmd) <= 330, len(cmd)
    e = dict(entries)
    e['cmdline'] = cmd.encode()
    body = b''
    for n in order:
        body += struct.pack('<16sII', n.encode(), len(e[n]), 0) + e[n] + b'\x00' * (-len(e[n]) % 16)
    body += b'\x00' * 24
    out = struct.pack('<II', 0x50554E58, len(body)) + body
    p = os.path.join(USB, name)
    with open(p, 'wb', buffering=0) as f:
        f.write(out)
        os.fsync(f.fileno())
    assert open(p, 'rb').read() == out, 'read back differs'
    print('%-22s %d B  sha %s  cmd(%d) ...%s' %
          (name, len(out), hashlib.sha256(out).hexdigest()[:16], len(cmd), cmd[-34:]))
    return out


out1 = build('payload.bin', ['glseed=0'])
out2 = build('payload-fbflip.bin', ['glseed=0', 'fb_flip=1'])

shutil.copyfile(os.path.join(USB, 'payload.bin'), os.path.join(OUT, 'payload-glseed0.bin'))
shutil.copyfile(os.path.join(USB, 'payload-fbflip.bin'), os.path.join(OUT, 'payload-glseed0-fbflip.bin'))
print('done')
