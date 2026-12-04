#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用新内核（GPU 卡死修复）替换 U 盘 payload 里的 kernel，其余条目原样保留。"""

import struct
import hashlib
import shutil
import os

OUT = r"C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out"
NEW_KERNEL = OUT + "/kernel-gpu-recover.macho"
USB = r"G:/payload.bin"

newk = open(NEW_KERNEL, "rb").read()
assert newk[:4] in (b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf"), "不是 mach-o"
print("new kernel:", len(newk), "sha", hashlib.sha256(newk).hexdigest()[:16])

d = open(USB, "rb").read()
m, s = struct.unpack_from("<II", d, 0)
assert m == 0x50554E58, "payload 头不对"

entries, order = {}, []
off = 8
while off < 8 + s:
    n, sz, _ = struct.unpack_from("<16sII", d, off)
    n = n.split(b"\0")[0].decode()
    off += 24
    entries[n] = d[off:off + sz]
    off += sz
    off += (-sz) % 16
    if not n:
        break
    order.append(n)

print("旧 kernel:", len(entries["kernel"]))
print("cmdline:", entries["cmdline"].rstrip(b"\0").decode())

shutil.copy(USB, OUT + "/payload-gpu-before-recover.bin")

entries["kernel"] = newk

def add(b, n, x):
    return b + struct.pack("<16sII", n.encode(), len(x), 0) + x + b"\0" * (-len(x) % 16)

body = b""
for n in order:
    body = add(body, n, entries[n])
body += b"\0" * 24
out = struct.pack("<II", 0x50554E58, len(body)) + body

open(OUT + "/payload-gpu-recover.bin", "wb").write(out)
open(USB, "wb").write(out)
print("payload:", len(out), "sha", hashlib.sha256(out).hexdigest()[:16])
