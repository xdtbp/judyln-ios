#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 WSL 里新打好的 ramdisk 写进 U 盘的 payload.bin，只换 ramdisk 一条。

顺序按项目约定：先把盘上旧的 payload.bin 滚成 payload-previous.bin，再写新文件，
fsync 之后整份回读比对，最后在 H:/xxnnuu/out 留一份永久备份。
kernel / bootdisk / cmdline 一律不动（本轮没重编内核）。
"""
import hashlib
import os
import shutil
import struct
import sys

PAYLOAD = 'G:/payload.bin'
PREV = 'G:/payload-previous.bin'
OUT = 'H:/xxnnuu/out'
RAMDISK = r'\\wsl.localhost\Hackios\root\sda-boot\root-dbuf.apfs'


def parse(path):
    d = open(path, 'rb').read()
    magic, size = struct.unpack_from('<II', d, 0)
    assert magic == 0x50554E58, 'not XNUP: %#x' % magic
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


def main():
    old = open(PAYLOAD, 'rb').read()
    entries, order = parse(PAYLOAD)
    print('payload 旧 sha %s  (%d B)' % (sha(old)[:16], len(old)))
    for n in order:
        print('  %-10s %10d B  %s' % (n, len(entries[n]), sha(entries[n])[:16]))

    new_ramdisk = open(RAMDISK, 'rb').read()
    if sha(new_ramdisk) == sha(entries['ramdisk']):
        print('ramdisk 没变，退出')
        return

    # 1. 滚动上一版
    if os.path.exists(PREV):
        os.remove(PREV)
    os.rename(PAYLOAD, PREV)
    shutil.copyfile(PREV, os.path.join(OUT, 'payload-previous-rolling.bin'))
    print('旧 payload 已滚成 payload-previous.bin (%s)' % sha(open(PREV, 'rb').read())[:16])

    # 2. 换 ramdisk 并写盘
    entries['ramdisk'] = new_ramdisk
    out = pack(entries, order)
    with open(PAYLOAD, 'wb', buffering=0) as f:
        f.write(out)
        f.flush()
        os.fsync(f.fileno())
    back = open(PAYLOAD, 'rb').read()
    assert back == out, '回读校验失败'
    print('payload 新 sha %s  (%d B)' % (sha(out)[:16], len(out)))
    print('  ramdisk    %10d B  %s' % (len(new_ramdisk), sha(new_ramdisk)[:16]))

    # 3. 永久备份
    name = 'payload-prof-%s.bin' % sha(out)[:8]
    dst = os.path.join(OUT, name)
    if not os.path.exists(dst):
        shutil.copyfile(PAYLOAD, dst)
    print('永久备份:', dst)

    # 4. 复验：解回 U 盘文件，逐条比
    ent2, ord2 = parse(PAYLOAD)
    assert ord2 == order
    for n in order:
        assert ent2[n] == entries[n], n
    print('逐条复验通过：kernel/bootdisk/cmdline 未动，ramdisk 已替换')


if __name__ == '__main__':
    main()
