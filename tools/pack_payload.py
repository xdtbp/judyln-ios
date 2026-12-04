#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pack_payload.py -- 唯一的 payload 打包器（取代 pack_fbscale / pack_xpcstub / pack_sensors）。

XNUP 格式：kernel / bootdisk / ramdisk / cmdline。只替换指定条目，其余逐字节不变。
默认预演；--apply 才写盘。写盘前把旧 payload.bin 滚动成 payload-previous.bin，
写后 fsync + 回读 + 逐条目复验，并在 out/ 留一份按 sha 命名的永久备份。

用法:
  python tools/pack_payload.py --ramdisk PATH [--apply]
  python tools/pack_payload.py --kernel PATH --append "fbscale=2" [--apply]
  python tools/pack_payload.py --remove "sensors_dbg=1" --apply
  python tools/pack_payload.py --show

选项:
  --kernel PATH     替换 kernel（通常是 WSL 编出的 mach.development.*）
  --ramdisk PATH    替换 ramdisk（APFS 镜像）
  --bootdisk PATH   替换 bootdisk
  --append "A B"    在 cmdline 末尾追加这些 token（已存在则跳过）
  --remove "A B"    从 cmdline 删除这些 token（按 key=value 的 key 匹配）
  --show            只打印当前 payload 的条目和 cmdline，不做事
  --apply           真正写盘（默认只预演）
"""
import argparse
import hashlib
import os
import shutil
import struct

# rexun: derive paths from the project root; override with REXUN_USB / REXUN_OUT.
_ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
USB = os.environ.get('REXUN_USB', 'G:/')
OUT = os.environ.get('REXUN_OUT', os.path.join(_ROOT, 'out'))
CMDLINE_MAX = 600          # 内核真上限 608 (xnuloader/loader.c:51)，留 8 B 余量
MAGIC = 0x50554E58


def parse(path):
    d = open(path, 'rb').read()
    magic, size = struct.unpack_from('<II', d, 0)
    assert magic == MAGIC, '不是 XNUP: ' + path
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
    return struct.pack('<II', MAGIC, len(body)) + body


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main():
    ap = argparse.ArgumentParser(description='XNUP payload 打包/修改（默认预演）')
    ap.add_argument('--kernel')
    ap.add_argument('--ramdisk')
    ap.add_argument('--bootdisk')
    ap.add_argument('--append', default='')
    ap.add_argument('--remove', default='')
    ap.add_argument('--show', action='store_true')
    ap.add_argument('--apply', action='store_true')
    a = ap.parse_args()

    payload = USB + 'payload.bin'
    if not os.path.isfile(payload):
        raise SystemExit('找不到 U 盘 payload: ' + payload)

    entries, order = parse(payload)
    print('当前 payload:', sha(open(payload, 'rb').read())[:8])
    for n in order:
        print('  %-10s %10d B  %s' % (n, len(entries[n]), sha(entries[n])[:8]))

    cmd = entries['cmdline'].rstrip(b'\x00').decode('utf-8', 'replace')
    if a.show:
        print('\ncmdline (%d B):' % len(cmd), cmd)
        return

    before = {n: sha(v) for n, v in entries.items()}
    for key, path in (('kernel', a.kernel), ('ramdisk', a.ramdisk), ('bootdisk', a.bootdisk)):
        if path:
            if not os.path.isfile(path):
                raise SystemExit('文件不存在: ' + path)
            entries[key] = open(path, 'rb').read()
            print('\n替换 %s <- %s (%d B, %s)' % (key, path, len(entries[key]), sha(entries[key])[:8]))

    toks = cmd.split()
    for t in a.remove.split():
        key = t.split('=')[0]
        toks = [x for x in toks if x.split('=')[0] != key]
    for t in a.append.split():
        key = t.split('=')[0]
        if all(x.split('=')[0] != key for x in toks):
            toks.append(t)
        else:
            print('  跳过已存在的 cmdline 参数:', t)
    new_cmd = ' '.join(toks)
    if new_cmd != cmd:
        if len(new_cmd) > CMDLINE_MAX:
            raise SystemExit('cmdline 超长 %d > %d' % (len(new_cmd), CMDLINE_MAX))
        entries['cmdline'] = new_cmd.encode() + b'\x00'
        print('\n新 cmdline (%d B):' % len(new_cmd), new_cmd)

    changed = [n for n in order if sha(entries[n]) != before[n]]
    print('\n变更条目:', ', '.join(changed) if changed else '（无）')
    out = pack(entries, order)
    print('新 payload (预计):', sha(out)[:8], len(out), 'B')

    if not changed:
        print('没有变更，退出。')
        return
    if not a.apply:
        print('\n预演结束，未改动 U 盘。加 --apply 才写盘。')
        return

    prev = USB + 'payload-previous.bin'
    if os.path.exists(prev):
        os.remove(prev)
    os.rename(payload, prev)
    tmp = payload + '.new'
    with open(tmp, 'wb', buffering=0) as f:
        f.write(out)
        f.flush()
        os.fsync(f.fileno())
    assert open(tmp, 'rb').read() == out, '临时文件回读失败'
    os.rename(tmp, payload)

    ent2, ord2 = parse(payload)
    assert ord2 == order
    for n in order:
        assert ent2[n] == entries[n], n + ' 复验失败'
    dst = os.path.join(OUT, 'payload-%s.bin' % sha(out)[:8])
    if not os.path.exists(dst):
        shutil.copyfile(payload, dst)
    print('\n写盘完成:', sha(out)[:8])
    print('永久备份:', dst)
    print('payload-previous.bin =', sha(open(prev, 'rb').read())[:8], '(可回退)')
    print('复验通过：条目顺序与内容一致')


if __name__ == '__main__':
    main()
