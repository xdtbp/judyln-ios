#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""新 ramdisk（GL 库带 glseed=0 开关）+ cmdline 追加 glseed=0。

依据（本次开机 klog，glblit=0 已生效）：
  waiting 从 15000us -> 175us，mirrored 0 个，帧时间 15381us（1800 帧平均）
  但 "handing the commands on" = 8662us，成了唯一大头：那是 glFlush() 里内核
  submit() 的 cache flush —— target_to_surface 每帧 IOSurfaceLock/Unlock 顶 seed，
  内核看到 seed 变了就把显示表面 11.7MB 刷出 CPU cache（源码注释自己写着 9.2ms）。
  glseed=0 不再顶 seed，内核就会跳过这次刷。
"""
import struct, hashlib, shutil, os

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'
RAM = r'C:/tmp_apfs/ramdisk-wrap.apfs'

cur = os.path.join(USB, 'payload.bin')
d = open(cur, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)
shutil.copy(cur, os.path.join(OUT, 'payload-before-glseed0.bin'))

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
words = [w for w in old.split() if not w.startswith('glseed=') and not w.startswith('glblit=')]
new = ' '.join(words + ['glblit=0', 'glseed=0'])
print('新 cmdline (%d 字节): %s' % (len(new), new))
assert len(new) <= 330, 'cmdline 太长'
entries['cmdline'] = new.encode()

ram = open(RAM, 'rb').read()
print('旧 ramdisk', hashlib.sha256(entries['ramdisk']).hexdigest()[:16])
entries['ramdisk'] = ram
print('新 ramdisk', hashlib.sha256(ram).hexdigest()[:16])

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


fb = os.path.join(USB, 'payload-glseed1.bin')
shutil.copy(cur, fb)
print('回退版已放 U 盘:', fb)

sha = fsync_write(cur, out)
shutil.copy(cur, os.path.join(OUT, 'payload-glseed0.bin'))
print()
print('payload', len(out), 'sha', sha)
print('kernel', hashlib.sha256(entries['kernel']).hexdigest()[:16])
