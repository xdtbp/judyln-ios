#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ABGR swizzle 修复：把新 ramdisk（B8G8R8A8 导入 + swizzle）替换进 payload，写 U 盘。
kernel 保留 refactor 版（19ec64fb），只换 ramdisk。
"""
import struct, hashlib, shutil, os

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'
RAM = r'C:/tmp_apfs/ramdisk-wrap.apfs'

cur = os.path.join(USB, 'payload.bin')
d = open(cur, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)

shutil.copy(cur, os.path.join(USB, 'payload-before-abgr.bin'))
shutil.copy(cur, os.path.join(OUT, 'payload-before-abgr.bin'))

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
print('旧 ramdisk', hashlib.sha256(entries['ramdisk']).hexdigest()[:16])
print('新 ramdisk', hashlib.sha256(ram).hexdigest()[:16])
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
    assert open(path, 'rb').read() == data, '回读不一致'
    return hashlib.sha256(data).hexdigest()[:16]

sha = fsync_write(cur, out)
print('payload 已写 G:/payload.bin, %d B, sha %s' % (len(out), sha))
shutil.copy(cur, os.path.join(OUT, 'payload-abgr.bin'))
print('本地备份: out/payload-abgr.bin')
print('回滚: G:/payload-before-abgr.bin')
