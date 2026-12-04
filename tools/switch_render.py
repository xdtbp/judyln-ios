#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
在同一个 payload 里切换渲染主路径。只改 cmdline 条目，kernel / bootdisk / ramdisk 一律不动，
所以 GLES 代码（libredwood-gl.dylib、libOSMesa、inject.c 的 hook）始终完整留在 ramdisk 里。

用法（Windows 侧，U 盘插在 G:）：
    python H:/xxnnuu/tools/switch_render.py show
    python H:/xxnnuu/tools/switch_render.py metal     # Metal 主，GLES 冷备 + 运行时自动让位（推荐）
    python H:/xxnnuu/tools/switch_render.py gles      # 回到已验证的 GLES 供帧
    python H:/xxnnuu/tools/switch_render.py nogles    # Metal 主且硬屏蔽 GLES（gl=0，Metal 失败则无画面，谨慎）

三档的区别只在 cmdline：
    metal   : camtl=1 metalscan=1 gl=1
    gles    : (无 camtl/metalscan)  gl=1
    nogles  : camtl=1 metalscan=1 gl=0

camtl=1   -> inject.c 的 window_server_keeps_opengl_es() 不再把 Metal 设备从 CA 移走
metalscan=1 -> Metal 侧允许向内核注册 scan 表面（只有 drawable->scan 拷贝成功才注册）
gl=0      -> inject.c 的 opengl_es() 不加载 libredwood-gl.dylib；库文件仍在 ramdisk，改回 gl=1 即恢复

cmdline 必须 <= 332 B（用户态 sysctl kern.bootargs 的截断线）；脚本会断言。
"""
import os
import sys
import shutil
import struct
import hashlib
import datetime

PAYLOAD = 'G:/payload.bin'
BACKUP_DIR = 'H:/xxnnuu/out'
LIMIT = 332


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


def tokens(cmd):
    return cmd.split()


def set_flag(ts, key, value):
    """把 key=value 放到最前（用户态 bootargs 只看前 332 字节），去掉同名旧项。"""
    ts = [t for t in ts if not t.startswith(key + '=')]
    return [key + '=' + value] + ts


def drop(ts, key):
    return [t for t in ts if not t.startswith(key + '=')]


def make_cmd(mode, current):
    ts = tokens(current)
    # 先归一：保证 gl=1、去掉可能存在的 gl=0
    ts = set_flag(ts, 'gl', '1')
    if mode == 'metal':
        ts = set_flag(ts, 'metalscan', '1')
        ts = set_flag(ts, 'camtl', '1')
    elif mode == 'gles':
        ts = drop(ts, 'metalscan')
        ts = drop(ts, 'camtl')
    elif mode == 'nogles':
        ts = set_flag(ts, 'metalscan', '1')
        ts = set_flag(ts, 'camtl', '1')
        ts = set_flag(ts, 'gl', '0')
    else:
        raise ValueError(mode)
    cmd = ' '.join(ts)
    # 332 字节硬限制：必要时丢掉两个纯诊断参数（顺序固定，保证可复现）
    if len(cmd) > LIMIT:
        for victim in ('gpudbg=1', 'touch_lat=1'):
            if len(cmd) <= LIMIT:
                break
            ts = [t for t in ts if t != victim]
            cmd = ' '.join(ts)
    assert len(cmd) <= LIMIT, 'cmdline %d B > %d' % (len(cmd), LIMIT)
    return cmd


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else 'show'
    entries, order = parse(PAYLOAD)
    cur = entries['cmdline'].rstrip(b'\0').decode()

    if mode == 'show':
        print('payload.bin sha', hashlib.sha256(open(PAYLOAD, 'rb').read()).hexdigest()[:16])
        print('cmdline %d B:' % len(cur), cur)
        print('  camtl=%s metalscan=%s gl=%s' % (
            'camtl=1' in cur, 'metalscan=1' in cur,
            [t for t in tokens(cur) if t.startswith('gl=')]))
        return

    new = make_cmd(mode, cur)
    if new == cur:
        print('已经是 %s 模式，无需改动' % mode)
        return

    stamp = datetime.datetime.now().strftime('%H%M%S')
    backup = os.path.join(BACKUP_DIR, 'payload-before-%s-%s.bin' % (mode, stamp))
    os.makedirs(BACKUP_DIR, exist_ok=True)
    shutil.copyfile(PAYLOAD, backup)

    entries['cmdline'] = new.encode() + b'\0'
    out = pack(entries, order)
    with open(PAYLOAD, 'wb', buffering=0) as f:
        f.write(out)
        os.fsync(f.fileno())
    assert open(PAYLOAD, 'rb').read() == out, '回读校验失败'

    print('模式 -> %s' % mode)
    print('cmdline %d B -> %d B (limit %d)' % (len(cur), len(new), LIMIT))
    print(new)
    print('payload.bin sha %s  (%d B)' % (hashlib.sha256(out).hexdigest()[:16], len(out)))
    print('备份:', backup)
    print('kernel/ramdisk 未动:',
          hashlib.sha256(entries['kernel']).hexdigest()[:16],
          hashlib.sha256(entries['ramdisk']).hexdigest()[:16])


if __name__ == '__main__':
    main()
