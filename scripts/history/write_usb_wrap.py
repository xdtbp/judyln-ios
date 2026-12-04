#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把新 ramdisk（Mesa A8B8G8R8 导入 + eagl 共享 alpha-first + 等待拆分计时）写进 U 盘的 payload。

只换 ramdisk，内核与 cmdline 一字不动（cmdline 现在是 325 字节，沙箱只给 334，
再动就要删参数了，这次不需要）。
"""
import struct, hashlib, shutil, os, sys

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'
RAM = r'C:/tmp_apfs/ramdisk-wrap.apfs'

cur = os.path.join(USB, 'payload.bin')
d = open(cur, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)
shutil.copy(cur, os.path.join(OUT, 'payload-before-wrap.bin'))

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

print('cmdline:', entries['cmdline'].rstrip(b'\0').decode(), '(%d bytes)' % len(entries['cmdline'].rstrip(b'\0')))
print('旧 ramdisk sha', hashlib.sha256(entries['ramdisk']).hexdigest()[:16], len(entries['ramdisk']))
ram = open(RAM, 'rb').read()
entries['ramdisk'] = ram
print('新 ramdisk sha', hashlib.sha256(ram).hexdigest()[:16], len(ram))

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
shutil.copy(cur, os.path.join(OUT, 'payload-wrap.bin'))

print()
print('payload', len(out), 'sha', sha)
print('kernel', hashlib.sha256(entries['kernel']).hexdigest()[:16])
