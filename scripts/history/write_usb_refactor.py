#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把重构后的内核(19ec64fb)打包进 payload，写 U 盘。

任务1：清理石山代码（重命名4个SDM845文件 + 移除6个SM6375文件 + cpufreq守卫）。
功能不变，只是内核小 36 万字节。cmdline/ramdisk 一律不动。
"""
import struct, hashlib, shutil, os

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'
KERNEL = r'C:/tmp_apfs/kernel-refactor.macho'

cur = os.path.join(USB, 'payload.bin')
d = open(cur, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)

# 备份
shutil.copy(cur, os.path.join(USB, 'payload-before-refactor.bin'))
shutil.copy(cur, os.path.join(OUT, 'payload-before-refactor.bin'))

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

print('条目:', {k: len(v) for k, v in entries.items()})

# 新内核
kern = open(KERNEL, 'rb').read()
print('旧 kernel %d B (%s)' % (len(entries.get('kernel', b'')), hashlib.sha256(entries.get('kernel', b'')).hexdigest()[:16]))
print('新 kernel %d B (%s)' % (len(kern), hashlib.sha256(kern).hexdigest()[:16]))
assert 'kernel' in entries, '没有 kernel 条目'
entries['kernel'] = kern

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
shutil.copy(cur, os.path.join(OUT, 'payload-refactor.bin'))
print('本地备份: out/payload-refactor.bin')
print('回滚: G:/payload-before-refactor.bin')
