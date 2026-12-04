#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 blit 版 ramdisk 换进 U 盘 payload（kernel/loader/cmdline 不动），fsync + 回读校验。"""
import struct, hashlib, shutil, os

NEW_RAMDISK = r'C:/tmp_apfs/ramdisk-refuse.apfs'
USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'

assert os.path.exists(os.path.join(USB, 'judyln.tag')), 'U 盘不在 ' + USB

ram = open(NEW_RAMDISK, 'rb').read()
print('新 ramdisk', len(ram), 'sha', hashlib.sha256(ram).hexdigest()[:16])

cur = os.path.join(USB, 'payload.bin')
d = open(cur, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)

shutil.copy(cur, os.path.join(OUT, 'payload-before-refuse.bin'))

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

print('旧 kernel sha', hashlib.sha256(entries['kernel']).hexdigest()[:16])
print('旧 ramdisk sha', hashlib.sha256(entries['ramdisk']).hexdigest()[:16])
entries['ramdisk'] = ram

body = b''
for n in order:
    body += struct.pack('<16sII', n.encode(), len(entries[n]), 0) + entries[n] + b'\0' * (-len(entries[n]) % 16)
body += b'\0' * 24
out = struct.pack('<II', 0x50554E58, len(body)) + body

def fsync_write(path, data):
    with open(path, 'wb', buffering=0) as f:
        f.write(data)
        os.fsync(f.fileno())
    back = open(path, 'rb').read()
    assert back == data, '回读不一致: %s' % path
    return hashlib.sha256(data).hexdigest()[:16]

p_sha = fsync_write(cur, out)
shutil.copy(cur, os.path.join(OUT, 'payload-refuse.bin'))

print()
print('payload', len(out), 'sha', p_sha)
print('kernel', hashlib.sha256(entries['kernel']).hexdigest()[:16], '(stages 版，未动)')
print('ramdisk', hashlib.sha256(entries['ramdisk']).hexdigest()[:16], '(blit 版)')
print('cmdline:', entries['cmdline'].rstrip(b'\0').decode())
print('OK: 已写入 U 盘并回读校验一致')
