#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断版：metal_profile=1 移到最前（让 Cryptex 旧二进制一定能读到，治 MPS 崩溃）
+ touch_lat=1（让 inject_sb 打印 CA 的 refreshRate/heartbeatRate/hardwareRefreshRate，
定位"帧间隔 100ms = 10fps"的根因）。
只改 cmdline，kernel/ramdisk 不动。
"""
import struct, hashlib, shutil, os

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'

cur = os.path.join(USB, 'payload.bin')
d = open(cur, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)

# 备份当前（68ac7c77 = fb_native 成功版）
shutil.copy(cur, os.path.join(USB, 'payload-fbnative-ok.bin'))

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

# 1) 把 metal_profile=1 提到最前面（去掉原来的）
words = old.split()
words = [w for w in words if not w.startswith('metal_profile=')]
new = 'metal_profile=1 ' + ' '.join(words)

# 2) 加 touch_lat=1（若没有）
if 'touch_lat=' not in new:
    new = new + ' touch_lat=1'

print('cmdline (%d B):' % len(new))
print(new)
assert len(new) <= 330, 'cmdline 太长 %d' % len(new)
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
shutil.copy(cur, os.path.join(OUT, 'payload-diag.bin'))
print('回滚: G:/payload-fbnative-ok.bin (=68ac7c77)')
