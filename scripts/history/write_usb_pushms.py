#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cmdline 加 gpu_push_ms=250：让内核按 seed 判断要不要把表面刷出 CPU cache。

依据（本次开机内核自己的计数器）：
  mi8gpu: cost: 3456 submissions: 2296310 us in the ring code,
                                 15408302 us flushing 15439760 KB in 4994 calls
  → 刷 cache 比提交本身贵 6.7 倍，平均每次 3MB / 约 3ms，1.45 次/提交。
  RedwoodGPU.cpp 的跳过条件：
      if (seed == b->seed && began - b->pushed < again) { skipped++; continue; }
  again = gGPUPushMS，默认 4ms。帧间隔 14.5ms › 4ms，窗口必然过期 → 每帧照刷不误。
  把窗口放到 250ms，seed 没变（CPU 没写过）就跳过；seed 变了（CPU 写过）仍照刷，
  正确性不变，只是不再为"没人写过"的表面白刷 11MB。
"""
import struct, hashlib, shutil, os

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'

cur = os.path.join(USB, 'payload.bin')
d = open(cur, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)
shutil.copy(cur, os.path.join(OUT, 'payload-before-pushms.bin'))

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
words = [w for w in old.split() if not w.startswith('gpu_push_ms=') and not w.startswith('glblit=')
         and not w.startswith('glseed=')]
new = ' '.join(words + ['glblit=0', 'glseed=0', 'gpu_push_ms=250'])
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


fb = os.path.join(USB, 'payload-pushms4.bin')
shutil.copy(cur, fb)
print('回退版已放 U 盘:', fb)

sha = fsync_write(cur, out)
shutil.copy(cur, os.path.join(OUT, 'payload-pushms250.bin'))
print()
print('payload', len(out), 'sha', sha)
print('kernel', hashlib.sha256(entries['kernel']).hexdigest()[:16])
print('ramdisk', hashlib.sha256(entries['ramdisk']).hexdigest()[:16])
