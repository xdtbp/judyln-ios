#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Repack the USB payload with the repacked ramdisk, nothing else touched."""

import hashlib
import struct

SRC = '/mnt/c/tmp_apfs/payload.bin'
NEW_RAMDISK = '/root/sda-boot/root-metal.apfs'
OUT = '/root/sda-boot/payload-gate.bin'

d = open(SRC, 'rb').read()
magic, size = struct.unpack_from('<II', d, 0)
assert magic == 0x50554E58, hex(magic)

entries, order = {}, []
off = 8
while off < 8 + size:
    name, sz, addr = struct.unpack_from('<16sII', d, off)
    name = name.split(b'\0')[0].decode()
    off += 24
    if not name:
        break
    entries[name] = (d[off:off + sz], addr)
    order.append(name)
    off += sz
    off += (-sz) % 16

ram = open(NEW_RAMDISK, 'rb').read()
assert len(ram) == len(entries['ramdisk'][0]), (len(ram), len(entries['ramdisk'][0]))
entries['ramdisk'] = (ram, entries['ramdisk'][1])

body = b''
for n in order:
    blob, addr = entries[n]
    body += struct.pack('<16sII', n.encode(), len(blob), addr) + blob + b'\0' * (-len(blob) % 16)
body += b'\0' * 24

out = struct.pack('<II', 0x50554E58, len(body)) + body
open(OUT, 'wb').write(out)
print('entries:', {k: len(v[0]) for k, v in entries.items()})
print('payload', len(out), 'sha', hashlib.sha256(out).hexdigest()[:16])
print('cmdline:', entries['cmdline'][0].rstrip(b'\0').decode())
