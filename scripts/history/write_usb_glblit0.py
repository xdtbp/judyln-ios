#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在 cmdline 末尾追加 glblit=0：CA 直接画进 IOSurface 的内存，帧末不再整屏拷贝。

实测依据（本次启动 klog）：
  frame 20..26: 18.8~35ms/帧，其中 "waiting: 8226 the pictures" —— 每帧一次
  texture -> mirror 的整屏 glBlitFramebuffer（1125x2436 = 2.74 Mpix），占了近一半帧时间。
  eagl.c 里 blit_targets 这个绕行是为了绕开一个 freedreno 的 bug（EXT_shader_framebuffer_fetch
  读到别的 tile 的像素），而那个 bug 后来由 freedreno-darwin.patch 的 fd6_draw.cc 从根上修了。
  所以先按文档给的开关 glblit=0 试回零拷贝路径。

同时把当前 payload 备份成 payload-glblit1.bin（万一出现画面缺块，改回这个即可）。
"""
import struct, hashlib, shutil, os

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'

cur = os.path.join(USB, 'payload.bin')
d = open(cur, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)
shutil.copy(cur, os.path.join(OUT, 'payload-before-glblit0.bin'))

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

old = entries['cmdline'].rstrip(b'\0').decode()
print('旧 cmdline (%d 字节): %s' % (len(old), old))
words = [w for w in old.split() if not w.startswith('glblit=')]
new = ' '.join(words + ['glblit=0'])
print('新 cmdline (%d 字节): %s' % (len(new), new))
assert len(new) <= 330, 'cmdline 超过沙箱可见的 334 字节'
entries['cmdline'] = new.encode()

body = b''
for n in order:
    body += struct.pack('<16sII', n.encode(), len(entries[n]), 0) + entries[n] + b'\0' * (-len(entries[n]) % 16)
body += b'\0' * 24
out = struct.pack('<II', 0x50554E58, len(body)) + body


def fsync_write(path, data):
    with open(path, 'wb', buffering=0) as f:
        f.write(data)
        os.fsync(f.fileno())
    assert open(path, 'rb').read() == data, '回读不一致'
    return hashlib.sha256(data).hexdigest()[:16]


# 先把"可回退"的那份放到 U 盘上，再覆盖 payload.bin
fb = os.path.join(USB, 'payload-glblit1.bin')
shutil.copy(cur, fb)
print('回退版已放 U 盘:', fb)

sha = fsync_write(cur, out)
shutil.copy(cur, os.path.join(OUT, 'payload-glblit0.bin'))
print()
print('payload', len(out), 'sha', sha)
print('kernel', hashlib.sha256(entries['kernel']).hexdigest()[:16])
print('ramdisk', hashlib.sha256(entries['ramdisk']).hexdigest()[:16])
