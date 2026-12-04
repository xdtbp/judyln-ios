#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回退 fb_native/fb_flip（dual-DSI split-pipe 下 scaleSet 只配了 SSPP0 导致错位花屏）。
回到 glblit=1 + gpu_push_ms=250 + sysmem 的画面正常状态，保留 metal_profile=1 最前 + touch_lat=1。
"""
import struct, hashlib, shutil, os

USB = r'G:/'
OUT = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out'

cur = os.path.join(USB, 'payload.bin')
d = open(cur, 'rb').read()
m, s = struct.unpack_from('<II', d, 0)
assert m == 0x50554E58, hex(m)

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
# 去掉 fb_flip / fb_native（这是花屏来源）
words = [w for w in old.split() if not w.startswith(('fb_flip=', 'fb_native='))]
new = ' '.join(words)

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
shutil.copy(cur, os.path.join(OUT, 'payload-nofbnative.bin'))
print('回滚: G:/payload-fbnative-ok.bin (=f9eab974 花屏版)')
