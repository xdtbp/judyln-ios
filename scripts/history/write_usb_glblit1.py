#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回到可用的合成路径（glblit=1），另外留一个定位用的实验版。

症状：透明区域显示为黑色 → 表面里的像素是"预乘黑的透明"(0,0,0,0)，但消费方没按 alpha 合成。
这条路和 glblit 直接相关：glblit=1 时 CA 画进自己的纹理、帧末 blit 进表面（alpha 由 blit 填满），
glblit=0 时 CA 直接画进 IOSurface（linear 资源），alpha/合成行为就变了。

payload.bin          glblit=1 gpu_push_ms=250        ← 可用，先刷这个
payload-glfetch0.bin glblit=0 glfetch=0 gpu_push_ms=250 ← 实验：怀疑直接画+帧缓冲读取(fetch)在
                                                         linear 表面上不对，关掉 fetch 看黑色是否消失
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
        if not w.startswith(('glblit=', 'glseed=', 'glfetch=', 'gpu_push_ms='))]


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
    print('%-20s %-46s sha %s' % (name, ' '.join(w for w in words if w.startswith(('glblit', 'glfetch', 'gpu_push'))),
                                  hashlib.sha256(out).hexdigest()[:16]))


build(base + ['glblit=1', 'gpu_push_ms=250'], 'payload.bin')
build(base + ['glblit=0', 'glfetch=0', 'gpu_push_ms=250'], 'payload-glfetch0.bin')
shutil.copy(os.path.join(USB, 'payload.bin'), os.path.join(OUT, 'payload-glblit1-pushms250.bin'))
print('done')
