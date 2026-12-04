#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""撤掉 glseed=0（它实测对性能无贡献：8150us vs 8662us，噪声级），保留 glblit=0 + gpu_push_ms=250。

同时给 U 盘放两版，方便一步切换：
  payload.bin        glblit=0 glseed=1 gpu_push_ms=250   ← 先试这个
  payload-noblit.bin glblit=1 glseed=1 gpu_push_ms=250   ← 若透明仍不对，改名覆盖 payload.bin
"""
import struct, hashlib, shutil, os

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'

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

base = [w for w in entries['cmdline'].rstrip(b'\0').decode().split()
        if not w.startswith(('glblit=', 'glseed=', 'gpu_push_ms='))]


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
    print('%-22s %s  sha %s  (%d 字节 cmdline)' % (name, cmd, hashlib.sha256(out).hexdigest()[:16], len(cmd)))
    return out


a = build(base + ['glblit=0', 'gpu_push_ms=250'], 'payload.bin')          # 主力：先试
b = build(base + ['glblit=1', 'gpu_push_ms=250'], 'payload-noblit.bin')   # 兜底：画面优先

shutil.copy(os.path.join(USB, 'payload.bin'), os.path.join(OUT, 'payload-glblit0-seed1.bin'))
shutil.copy(os.path.join(USB, 'payload-noblit.bin'), os.path.join(OUT, 'payload-noblit.bin'))
print()
print('payload.bin        ', len(a), 'B')
print('payload-noblit.bin ', len(b), 'B')
