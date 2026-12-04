#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pack_offline.py -- build a payload when the USB stick is NOT plugged in.

pack_payload.py always reads G:/payload.bin as its base. With no stick there is nothing to read,
so this does the same parse/pack against a named file in out/ and writes the result back to out/.
It never touches G:. When the stick comes back:

    copy /Y H:\\xxnnuu\\out\\payload-<sha8>.bin G:\\payload.bin

Usage:
  python tools/pack_offline.py --show
  python tools/pack_offline.py --kernel out/kernel-XXXX.bin --append "fb_bind=0 gpu_wire=2"
"""
import argparse
import hashlib
import os
import struct

OUT = 'H:/xxnnuu/out'
DEFAULT_BASE = OUT + '/payload-296b7dce.bin'
CMDLINE_MAX = 600
MAGIC = 0x50554E58


def fail(msg):
    # Not assert: -O would drop every check in this file, and the checks are the point.
    raise SystemExit(msg)


def parse(path):
    d = open(path, 'rb').read()
    magic, size = struct.unpack_from('<II', d, 0)
    if magic != MAGIC:
        fail('not XNUP: ' + path)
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
    # The four this tool knows how to substitute, in whatever order the image carries them:
    # an image with the same entries in a different order is still valid.
    if set(order) != {'kernel', 'bootdisk', 'ramdisk', 'cmdline'}:
        fail('unexpected entries: %r' % (order,))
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
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default=DEFAULT_BASE)
    ap.add_argument('--kernel')
    ap.add_argument('--ramdisk')
    ap.add_argument('--bootdisk')
    ap.add_argument('--append', default='')
    ap.add_argument('--remove', default='')
    ap.add_argument('--show', action='store_true')
    ap.add_argument('--out')
    a = ap.parse_args()

    if not os.path.isfile(a.base):
        fail('base payload missing: ' + a.base)
    entries, order = parse(a.base)
    print('base:', os.path.basename(a.base), sha(open(a.base, 'rb').read())[:8])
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
                fail('missing: ' + path)
            entries[key] = open(path, 'rb').read()
            print('\nreplace %s <- %s (%d B, %s)' % (key, path, len(entries[key]), sha(entries[key])[:8]))

    toks = cmd.split()
    for t in a.remove.split():
        key = t.split('=')[0]
        toks = [x for x in toks if x.split('=')[0] != key]
    for t in a.append.split():
        key = t.split('=')[0]
        if all(x.split('=')[0] != key for x in toks):
            toks.append(t)
        else:
            print('  already present, skipped:', t)
    new_cmd = ' '.join(toks)
    if new_cmd != cmd:
        if len(new_cmd) > CMDLINE_MAX:
            fail('cmdline too long %d > %d' % (len(new_cmd), CMDLINE_MAX))
        entries['cmdline'] = new_cmd.encode() + b'\x00'
        print('\nnew cmdline (%d B):' % len(new_cmd), new_cmd)

    changed = [n for n in order if sha(entries[n]) != before[n]]
    print('\nchanged entries:', ', '.join(changed) if changed else '(none)')
    if not changed:
        print('nothing to do')
        return
    out = pack(entries, order)
    name = sha(out)[:8]
    dst = a.out or (OUT + '/payload-%s.bin' % name)
    with open(dst, 'wb') as f:
        f.write(out)
    if open(dst, 'rb').read() != out:
        fail('read-back differs from what was built')
    e2, o2 = parse(dst)
    if o2 != order or any(e2[n] != entries[n] for n in order):
        fail('verify failed: entry order or content')
    print('\nWROTE %s  (%s, %d B)  [verified: order and every entry identical]' % (dst, name, len(out)))
    print('when the stick is back:  copy /Y %s G:\\payload.bin' % dst.replace('/', '\\'))


if __name__ == '__main__':
    main()
