#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""最终修复：kernel(fb_flip size 放宽) + cmdline(haptic=3 + fb_native=1) + ramdisk(ABGR)。
解决：卡顿(fb_native DPU缩放)、撕裂(fb_flip三缓冲)、震动(haptic=3)、小图标(ABGR已在前)。
"""
import struct, hashlib, shutil, os

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'
KERNEL = r'C:/tmp_apfs/kernel-fbflip.macho'

cur = os.path.join(USB, 'payload.bin')
d = open(cur, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)

shutil.copy(cur, os.path.join(USB, 'payload-before-final.bin'))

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

# 新内核
kern = open(KERNEL, 'rb').read()
print('kernel: %s -> %s' % (hashlib.sha256(entries['kernel']).hexdigest()[:16], hashlib.sha256(kern).hexdigest()[:16]))
entries['kernel'] = kern

# cmdline：haptic=1 -> haptic=3，加 fb_native=1
old = entries['cmdline'].rstrip(b'\0').decode()
new = old.replace('haptic=1', 'haptic=3')
if 'fb_native=' not in new:
    new = new.replace('fb_flip=1', 'fb_flip=1 fb_native=1')
print('cmdline (%d B): %s' % (len(new), new))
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

sha = fsync_write(cur, out)
print('payload 已写 G:/payload.bin, %d B, sha %s' % (len(out), sha))
shutil.copy(cur, os.path.join(OUT, 'payload-final.bin'))
print('回滚: G:/payload-before-final.bin')
