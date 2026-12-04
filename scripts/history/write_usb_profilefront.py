#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 metal_profile=1 放到 cmdline 最前面。

原因：SpringBoard 加载的 RedwoodMetal 是旧版（feature profile 默认 0），它从 kern.bootargs 里
找 "metal_profile="，找到才覆盖。之前放在末尾，沙箱只给 332 字节、值被截掉，于是 strtoul("")=0。
放到最前面（bootargs 第 ~118 字节处）就能被读到 -> profile=1 -> MPS 接受。
"""
import struct, hashlib, shutil, os

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'

cur = os.path.join(USB, 'payload.bin')
d = open(cur, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)
shutil.copy(cur, os.path.join(OUT, 'payload-before-profilefront.bin'))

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
print('旧 cmdline:', old)

# 去掉可能残留的 metal_profile=，再把新的放到最前
words = [w for w in old.split() if not w.startswith('metal_profile=') and w != 'metal=1']
new = 'metal_profile=1 ' + ' '.join(words)
print('新 cmdline:', new)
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
shutil.copy(cur, os.path.join(OUT, 'payload-profilefront.bin'))

print()
print('payload', len(out), 'sha', sha)
print('kernel', hashlib.sha256(entries['kernel']).hexdigest()[:16])
print('ramdisk', hashlib.sha256(entries['ramdisk']).hexdigest()[:16])
print('bootargs 前缀约 118 字节，metal_profile=1 位于最前 -> 完整可读')
print('OK: 已写入 U 盘并回读校验一致')
