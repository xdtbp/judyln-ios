import struct, hashlib, os, shutil

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'

def read_payload(path):
    d = open(path, 'rb').read()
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
    return entries, order

def write_payload(entries, order, name, extra):
    base = entries['cmdline'].rstrip(b'\x00').decode()
    words = [w for w in base.split() if not w.startswith(('glseed=', 'fb_flip='))]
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
    assert open(p, 'rb').read() == out
    print('%-24s %d B  sha %s  ...%s' % (name, len(out), hashlib.sha256(out).hexdigest()[:16], cmd[-34:]))
    return out

# base = no glseed, no fb_flip (8c5819a8)
entries, order = read_payload(os.path.join(USB, 'payload-nofix-8c58.bin'))
out = write_payload(entries, order, 'payload-fbflip-only.bin', ['fb_flip=1'])
shutil.copyfile(os.path.join(USB, 'payload-fbflip-only.bin'), os.path.join(OUT, 'payload-fbflip-only.bin'))
print('done')
