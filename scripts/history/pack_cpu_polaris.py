#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 U 盘 payload 里的 kernel 换成新内核（SMMU serve-after-fault + CP 侧诊断），其余条目与 cmdline 原样保留。"""

import struct
import hashlib
import shutil

OUT = r"C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out"
NEW_KERNEL = OUT + "/kernel-cpu-polaris.macho"
USB = r"G:/payload.bin"

newk = open(NEW_KERNEL, "rb").read()
assert newk[:4] in (b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf"), "不是 mach-o"
print("new kernel:", len(newk), "sha", hashlib.sha256(newk).hexdigest()[:16])

d = open(USB, "rb").read()
magic, size = struct.unpack_from("<II", d, 0)
assert magic == 0x50554E58, "payload 头不对"

entries, order, off = {}, [], 8
while off < 8 + size:
    n, sz, _ = struct.unpack_from("<16sII", d, off)
    n = n.split(b"\0")[0].decode()
    off += 24
    entries[n] = d[off:off + sz]
    off += sz
    off += (-sz) % 16
    if not n:
        break
    order.append(n)

print("old kernel:", len(entries["kernel"]), "sha", hashlib.sha256(entries["kernel"]).hexdigest()[:16])
print("cmdline:", entries["cmdline"].rstrip(b"\0").decode())

shutil.copy(USB, OUT + "/payload-before-polaris.bin")

entries["kernel"] = newk


def add(b, n, x):
    return b + struct.pack("<16sII", n.encode(), len(x), 0) + x + b"\0" * (-len(x) % 16)


body = b""
for n in order:
    body = add(body, n, entries[n])
body += b"\0" * 24
out = struct.pack("<II", 0x50554E58, len(body)) + body

# 回读自检：kernel 条目必须与新 macho 逐字节一致
assert struct.unpack_from("<II", out, 0)[0] == 0x50554E58
o, found = 8, False
while o < len(out):
    n, sz, _ = struct.unpack_from("<16sII", out, o)
    n = n.split(b"\0")[0].decode()
    o += 24
    if n == "kernel":
        assert out[o:o + sz] == newk, "kernel 条目回读不一致"
        found = True
    o += sz + (-sz) % 16
    if not n:
        break
assert found, "kernel 条目丢了"

open(OUT + "/payload-cpu-polaris.bin", "wb").write(out)
open(USB, "wb").write(out)
print("payload:", len(out), "sha", hashlib.sha256(out).hexdigest())
