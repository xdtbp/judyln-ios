#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把新内核 + 新 loader 写进 U 盘 payload.bin / loader.efi（Windows 路径版）。"""
import struct, hashlib, shutil, os

NEW_KERNEL = r'C:/tmp_apfs/kernel-stages.macho'
NEW_LOADER = r'C:/tmp_apfs/loader-stages.efi'
USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'

assert os.path.exists(os.path.join(USB, 'judyln.tag')), 'U 盘不在 ' + USB

newk = open(NEW_KERNEL, 'rb').read()
assert newk[:4] in (b'\xcf\xfa\xed\xfe', b'\xfe\xed\xfa\xcf'), '不是 mach-o'
print('新内核', len(newk), 'sha', hashlib.sha256(newk).hexdigest()[:16])

newloader = open(NEW_LOADER, 'rb').read()
print('新 loader', len(newloader), 'sha', hashlib.sha256(newloader).hexdigest()[:16])

cur_payload = os.path.join(USB, 'payload.bin')
d = open(cur_payload, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)

shutil.copy(cur_payload, os.path.join(OUT, 'payload-before-stages.bin'))
shutil.copy(os.path.join(USB, 'loader.efi'), os.path.join(OUT, 'loader-before-stages.efi'))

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

print('旧 kernel', len(entries['kernel']), 'sha', hashlib.sha256(entries['kernel']).hexdigest()[:16])
entries['kernel'] = newk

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

p_sha = fsync_write(cur_payload, out)
l_sha = fsync_write(os.path.join(USB, 'loader.efi'), newloader)

shutil.copy(cur_payload, os.path.join(OUT, 'payload-stages.bin'))
shutil.copy(os.path.join(USB, 'loader.efi'), os.path.join(OUT, 'loader-stages.efi'))
shutil.copy(NEW_KERNEL, os.path.join(OUT, 'kernel-stages.macho'))

print()
print('payload', len(out), 'sha', p_sha)
print('loader  ', len(newloader), 'sha', l_sha)
print('cmdline :', entries['cmdline'].rstrip(b'\0').decode())
print('OK: 已写入 U 盘并回读校验一致')
