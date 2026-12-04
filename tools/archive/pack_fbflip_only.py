#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""黄金基线 payload + 新内核 + 只加 fb_flip=1，其他完全不变。

从当前 U 盘的 payload.bin（黄金基线 3e620c09）出发：
  1. 只替换 kernel 条目（用新编译的干净内核 e5ed0ea5）
  2. 只给 cmdline 追加 " fb_flip=1"（其他参数原样保留）
  3. ramdisk / bootdisk 及其余条目完全不动
"""
import hashlib, os, struct

PAYLOAD = 'G:/payload.bin'
PREV = 'G:/payload-previous.bin'
OUT = 'H:/xxnnuu/out'
KERNEL = r'\\wsl.localhost\Hackios\root\dipper-xnu\work\hackios\xnu-src\xnu-8796.121.2\BUILD\obj\DEVELOPMENT_ARM64_BCM2837\mach.development.bcm2837'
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

new_kernel = open(KERNEL, 'rb').read()
print('\n新内核:', sha(new_kernel)[:16], len(new_kernel), 'B')

# 只追加 fb_flip=1（若 cmdline 里还没有）
old_cmd = entries['cmdline']
print('原 cmdline (%d B):' % len(old_cmd))
print('  ', old_cmd.decode('utf-8', 'replace'))
if b'fb_flip' not in old_cmd:
    new_cmd = old_cmd.rstrip(b'\x00') + b' fb_flip=1'
else:
    new_cmd = old_cmd.rstrip(b'\x00')
    print('  (cmdline 已含 fb_flip，不重复加)')
assert len(new_cmd) <= CMDLINE_MAX, 'cmdline 超长 %d' % len(new_cmd)
new_cmd = new_cmd + b'\x00'  # 保持原条目 NUL 结尾
print('新 cmdline (%d B):' % len(new_cmd))
print('  ', new_cmd.decode('utf-8', 'replace'))

# 只换 kernel + cmdline，ramdisk/bootdisk 不动
entries['kernel'] = new_kernel
entries['cmdline'] = new_cmd

# 1. 滚动旧 payload
if os.path.exists(PREV):
    os.remove(PREV)
os.rename(PAYLOAD, PREV)

# 2. 写新 payload
out = pack(entries, order)
tmp = PAYLOAD + '.new'
with open(tmp, 'wb', buffering=0) as f:
    f.write(out); f.flush(); os.fsync(f.fileno())
assert open(tmp,'rb').read() == out, '回读校验失败'
os.rename(tmp, PAYLOAD)
print('\n新 payload:', sha(out)[:16], len(out), 'B')

# 3. 永久备份
dst = os.path.join(OUT, 'payload-%s.bin' % sha(out)[:8])
if not os.path.exists(dst):
    import shutil; shutil.copyfile(PAYLOAD, dst)
print('永久备份:', dst)

# 4. 复验
ent2, ord2 = parse(PAYLOAD)
assert ord2 == order and ent2['kernel'] == new_kernel and ent2['cmdline'] == new_cmd
print('复验通过：只换了 kernel + cmdline(加 fb_flip=1)，ramdisk/bootdisk 未动')
