#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GMEM 字节序修复版：换新 ramdisk(含 BGRA→linear 的 libOSMesa) + cmdline sysmem→gmem。

从当前 U 盘 payload（7ee11e6b，fb_native）出发：
  1. 替换 ramdisk（root-dbuf.apfs，含新 libOSMesa）
  2. cmdline 的 FD_MESA_DEBUG=sysmem 改成 FD_MESA_DEBUG=gmem
  3. kernel/bootdisk 不动
"""
import hashlib, os, struct

PAYLOAD = 'G:/payload.bin'
PREV = 'G:/payload-previous.bin'
OUT = 'H:/xxnnuu/out'
RAMDISK = r'\\wsl.localhost\Hackios\root\sda-boot\root-dbuf.apfs'
CMDLINE_MAX = 600

def parse(path):
    d = open(path, 'rb').read()
    magic, size = struct.unpack_from('<II', d, 0)
    assert magic == 0x50554E58, 'not XNUP'
    entries, order = {}, []
    off = 8
    while off < 8 + size:
        n, sz, addr = struct.unpack_from('<16sII', d, off)
        n = n.split(b'\x00')[0].decode()
        off += 24
        if not n:
            break
        entries[n] = d[off:off + sz]
        order.append(n)
        off += sz + (-sz) % 16
    return entries, order

def pack(entries, order):
    body = b''
    for n in order:
        body += struct.pack('<16sII', n.encode(), len(entries[n]), 0)
        body += entries[n] + b'\0' * (-len(entries[n]) % 16)
    body += b'\0' * 24
    return struct.pack('<II', 0x50554E58, len(body)) + body

def sha(b):
    return hashlib.sha256(b).hexdigest()

entries, order = parse(PAYLOAD)
print('当前 payload:', sha(open(PAYLOAD,'rb').read())[:16])
for n in order:
    print('  %-10s %10d B  %s' % (n, len(entries[n]), sha(entries[n])[:16]))

new_ramdisk = open(RAMDISK, 'rb').read()
print('\n新 ramdisk:', sha(new_ramdisk)[:16], len(new_ramdisk), 'B')

old_cmd = entries['cmdline']
print('原 cmdline:', old_cmd.decode('utf-8','replace'))
new_cmd = old_cmd.replace(b'sysmem', b'gmem')
assert b'gmem' in new_cmd and b'sysmem' not in new_cmd, 'cmdline 替换失败'
print('新 cmdline:', new_cmd.decode('utf-8','replace'))

entries['ramdisk'] = new_ramdisk
entries['cmdline'] = new_cmd

if os.path.exists(PREV):
    os.remove(PREV)
os.rename(PAYLOAD, PREV)
out = pack(entries, order)
tmp = PAYLOAD + '.new'
with open(tmp, 'wb', buffering=0) as f:
    f.write(out); f.flush(); os.fsync(f.fileno())
assert open(tmp,'rb').read() == out
os.rename(tmp, PAYLOAD)
print('\n新 payload:', sha(out)[:16], len(out), 'B')
dst = os.path.join(OUT, 'payload-%s.bin' % sha(out)[:8])
if not os.path.exists(dst):
    import shutil; shutil.copyfile(PAYLOAD, dst)
print('永久备份:', dst)
ent2, ord2 = parse(PAYLOAD)
assert ord2 == order and ent2['ramdisk'] == new_ramdisk and ent2['cmdline'] == new_cmd
print('复验通过：换 ramdisk + sysmem→gmem')
