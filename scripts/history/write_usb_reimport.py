#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""新 ramdisk（glTexImage2D 之后把表面绑回去）+ 两版 payload。

payload.bin      glblit=0 gpu_push_ms=250   ← 验证「真黑」的修法；成了就白拿 9ms
payload-safe.bin glblit=1 gpu_push_ms=250   ← 已知可用（不给表面重绑定也不影响它）
"""
import struct, hashlib, shutil, os

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'
RAM = r'C:/tmp_apfs/ramdisk-wrap.apfs'

cur = os.path.join(USB, 'payload.bin')
d = open(cur, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)

entries, order = {}, []
off = 8
while off < 8 + s:
    n, sz, addr = struct.unpack_from('<16sII', d, off)
    n = n.split(b'\0')[0].decode()
    off += 24
    if not n:
        break
    entries[n] = d[off:off + sz]
    order.append(n)
    off += sz
    off += (-sz) % 16

ram = open(RAM, 'rb').read()
print('旧 ramdisk', hashlib.sha256(entries['ramdisk']).hexdigest()[:16], '-> 新', hashlib.sha256(ram).hexdigest()[:16])
entries['ramdisk'] = ram

base = [w for w in entries['cmdline'].rstrip(b'\0').decode().split()
        if not w.startswith(('glblit=', 'glseed=', 'glfetch=', 'gpu_push_ms=', 'fb_flip='))]


def build(words, name):
    cmd = ' '.join(words)
    assert len(cmd) <= 330, 'cmdline 太长: %d' % len(cmd)
    e = dict(entries)
    e['cmdline'] = cmd.encode()
    body = b''
    for n in order:
        body += struct.pack('<16sII', n.encode(), len(e[n]), 0) + e[n] + b'\0' * (-len(e[n]) % 16)
    body += b'\0' * 24
    out = struct.pack('<II', 0x50554E58, len(body)) + body
    path = os.path.join(USB, name)
    with open(path, 'wb', buffering=0) as f:
        f.write(out)
        os.fsync(f.fileno())
    assert open(path, 'rb').read() == out, '回读不一致'
    print('%-16s %-40s sha %s' % (name, ' '.join(w for w in words if w.startswith(('glblit', 'gpu_push'))),
                                  hashlib.sha256(out).hexdigest()[:16]))


build(base + ['glblit=0', 'gpu_push_ms=250'], 'payload.bin')
build(base + ['glblit=1', 'gpu_push_ms=250'], 'payload-safe.bin')
shutil.copy(os.path.join(USB, 'payload.bin'), os.path.join(OUT, 'payload-reimport-glblit0.bin'))
shutil.copy(os.path.join(USB, 'payload-safe.bin'), os.path.join(OUT, 'payload-reimport-safe.bin'))
print('done')
