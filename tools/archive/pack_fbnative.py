#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fb_native 版 payload：换新内核(双管道缩放) + 加 fb_native=1，其他不变。

从当前 U 盘稳定 payload（a05c080f，已含 fb_flip=1）出发：
  1. 替换 kernel 为 fb_native 改造版（803ad769）
  2. cmdline 追加 fb_native=1（fb_flip=1 已有，fb_mailbox 默认开）
  3. ramdisk/bootdisk 不动
注意：本脚本需手动确认后执行，因为 fb_native 双管道缩放未上机验证。
"""
import hashlib, os, struct

PAYLOAD = 'G:/payload.bin'
PREV = 'G:/payload-previous.bin'
OUT = 'H:/xxnnuu/out'
KERNEL = r'H:/xxnnuu/out/kernel-fbnative-803ad769.bin'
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

new_kernel = open(KERNEL, 'rb').read()
print('新内核:', sha(new_kernel)[:16], len(new_kernel), 'B')

old_cmd = entries['cmdline']
print('原 cmdline:', old_cmd.decode('utf-8','replace'))
if b'fb_native' not in old_cmd:
    new_cmd = old_cmd.rstrip(b'\x00') + b' fb_native=1'
else:
    new_cmd = old_cmd.rstrip(b'\x00')
assert len(new_cmd) <= CMDLINE_MAX
new_cmd = new_cmd + b'\x00'
print('新 cmdline:', new_cmd.decode('utf-8','replace'))

entries['kernel'] = new_kernel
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
assert ord2 == order and ent2['kernel'] == new_kernel and ent2['cmdline'] == new_cmd
print('复验通过：换内核 + 加 fb_native=1')
