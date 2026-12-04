#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cmdline 加 fb_flip=1：三缓冲 + DPU 直接扫描输出（参考项目的正常形态）。

依据：
- 我们的 MiniIOMobileFramebuffer.cpp 里 fb_flip 默认 0：
    fb_flip=1 (EXP-0130): the frames are not drawn into the boot framebuffer under the display hardware's reading
    but into one of three buffers of our own ... and the DPU's pipe SSPP0 is pointed at the finished one ...
    the picture changes between two refreshes, so it cannot tear.
    fb_mailbox=1（默认）: 完成的帧直接顶掉还没被取走的那一帧，"the presenting thread never stops"。
- 参考仓库 hackios-xnu-kernel 的显示注释：frames land in one of three reserved scanout buffers and are latched by
  the panel's own tear effect —— 也就是上游默认就是三缓冲，我们是关着的。
- 现状 fb_flip=0 时帧要画进 DPU 正在读的 boot framebuffer，驱动必须等面板 + CPU 缩放，
  CA 在 swap 处被拖住 → 实测两帧间隔 33~50ms（= 2 个 vsync），而 GL 只占 17.5ms。

flipLog 走 loader_log_putc，能进日志，所以成败都能看到原因。
"""
import struct, hashlib, shutil, os

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'

cur = os.path.join(USB, 'payload.bin')
d = open(cur, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)
shutil.copy(cur, os.path.join(OUT, 'payload-before-fbflip.bin'))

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
words = [w for w in old.split() if not w.startswith(('fb_flip=', 'fb_partial=', 'fb_mailbox='))]
new = ' '.join(words + ['fb_flip=1'])
print('新 cmdline (%d 字节): %s' % (len(new), new))
assert len(new) <= 330, 'cmdline 太长'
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


fb = os.path.join(USB, 'payload-fbflip0.bin')
shutil.copy(cur, fb)
print('回退版已放 U 盘:', fb)

sha = fsync_write(cur, out)
shutil.copy(cur, os.path.join(OUT, 'payload-fbflip1.bin'))
print()
print('payload', len(out), 'sha', sha)
print('kernel', hashlib.sha256(entries['kernel']).hexdigest()[:16])
